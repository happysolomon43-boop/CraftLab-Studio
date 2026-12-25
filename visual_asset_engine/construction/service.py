"""Construction candidates owned by the Studio production project.

No independent project, acceptance, registry, or production clock. Native
candidates provide evidence for later kernel obligations, never approval.
"""
from pathlib import Path
from fractions import Fraction
import argparse, copy, hashlib, html, json, shutil, subprocess, tempfile, zipfile
from reference_engine.common import ROOT, project, digest, identifier, write
from production_engine import kernel
from . import specification as spec, evidence, assertions, techniques
from .contracts import require, fields, rel, file, sha, canonical, STAGES, rows
from visual_asset_engine.interoperability import coordinates
from production_engine.construction_timing import camera_at, dialogue_evidence, encode

SCHEMA='studio-construction-request/v1'
BUNDLE='studio-construction-candidate/v1'
STORE='construction_candidates'
BRIDGE='construction_interop'
TRIALS='engineering_trials'
MAX_BYTES=2*1024**3
PACKAGE=Path(__file__).resolve().parent


def input_file(root,name):
    kernel.relative(name)
    require(name.split('/')[0] not in (STORE,BRIDGE,TRIALS,'engineering_inspections'), 'Candidate output cannot be an authored input')
    return kernel.safe_file(root,name)


def check_clock(mapping, local, clock):
    fields(mapping,('mode',),('start_frame',),'construction clock mapping')
    if mapping['mode']=='diagnostic':
        require(set(mapping)=={'mode'},'Diagnostic clock cannot claim a production interval')
        return {'mode':'diagnostic','local':copy.deepcopy(local),'production_interval':None}
    require(mapping['mode']=='production' and set(mapping)=={'mode','start_frame'},'Unknown clock mapping')
    start=mapping['start_frame'];require(type(start) is int and start>=0,'Production start must be a zero-based integer')
    # Native authored samples use integer frames. No silent rate conversion/rounding.
    require(Fraction(local['fps'],1)==Fraction(clock['fps_num'],clock['fps_den']),'Local frame rate differs from canonical production rate')
    end=start+local['end']-local['start']+1
    require(end<=clock['frames'],'Construction sample interval exceeds production')
    return {'mode':'production','local':copy.deepcopy(local),'production_interval':[start,end], 'frame_offset':start-local['start']}


def check_mapping(d, request, graph, contract):
    mapping=request['requirement_map'];subject=request['subject'];local=rows(d['requirements'],'local requirements')
    required={k for k,r in local.items() if r['mandatory']};require(isinstance(mapping,dict) and set(mapping)==required,'Every mandatory construction requirement must map to a kernel requirement')
    sources=rows(d['sources'],'construction sources');authority={r['id']:r for r in contract['authority']['sources']}
    for lid,rid in mapping.items():
        require(isinstance(rid,str) and rid in graph['requirements'],'Unknown kernel requirement '+str(rid));r=graph['requirements'][rid];l=local[lid]
        require(r.get('subject')==subject and r['mandatory'],'Construction requirement maps to the wrong subject or optional requirement')
        require(r['basis']==l['basis'],'Construction basis differs from kernel requirement: '+lid)
        if l['basis'] in ('observed','stated'):
            refs={sources[x]['sha256'] for x in l['sources']};require({authority[x]['sha256'] for x in r['source_ids']}<=refs,'Construction requirement lacks protected kernel source: '+lid)
    return sorted(set(r['id'] for r in graph['requirements'].values() if r.get('subject')==subject and r['mandatory'])-set(mapping.values()))


def load_request(root,request_path,*,_draft_contract=None):
    root=Path(root);require(root.is_dir() and not root.is_symlink(),'Invalid production project root');root=root.resolve();s,g=kernel.load(root)
    old=s['contract'].get('progressive',{}).get('design',{});new=(_draft_contract or {}).get('progressive',{}).get('design',{});migration=bool(old and 'art_direction' not in old and 'art_direction' in new and {k:v for k,v in new.items() if k not in ('art_direction','reference_landmarks')}==old)
    kernel.authority_current(root,s['contract'],s['native_metadata_sha256'],s['native_reference_sha256'],_legacy_migration=migration)
    if _draft_contract is not None:
        # Pure compilation against proposed graph changes; never authorizes native execution.
        require(_draft_contract['authority']==s['contract']['authority'],'Draft construction contract cannot change protected authority');g=kernel.validate_contract(_draft_contract);s={**s,'contract':_draft_contract,'contract_sha256':kernel.canonical(_draft_contract)}
    p=input_file(root,request_path);request=kernel.read(p)
    fields(request,('schema','subject','specification','coordinates','clock','requirement_map'),label='construction request');require(request['schema']==SCHEMA,'Unknown construction request');identifier(request['subject']);require(request['subject'] in g['subjects'],'Construction subject must exist in the unified kernel')
    require(request['specification']!=request_path,'Request and specification must be distinct');coords=coordinates.validate(request['coordinates']);require(coords['unit']=='metre','Construction recipes use metre-space; explicit metres-to-studs contract required')
    sp=input_file(root,request['specification']);d=spec.normalize(kernel.read(sp));c,inputs,stages,blockers=spec.validate(sp.parent,d)
    files={n:(sp.parent/n).relative_to(root).as_posix() for n in inputs};[input_file(root,x) for x in files.values()]
    uncovered=check_mapping(d,request,g,s['contract']);clock=check_clock(request['clock'],c['timeline'],s['contract']['authority']['clock'])
    if clock['mode']=='production':
        for rid in request['requirement_map'].values():
            interval=g['requirements'][rid].get('interval')
            if interval is not None:require(clock['production_interval'][0]<=interval[0] and interval[1]<=clock['production_interval'][1],'Mapped requirement interval lies outside construction samples')
    return {'root':root,'request_path':request_path,'request':request,'spec_path':request['specification'],'spec':d,'compiled':c,'inputs':files,'stages':stages,'blockers':blockers,'clock':clock,'coordinates':coords,'kernel':s,'uncovered':uncovered}


def describe(ctx):
    c=ctx['compiled'];d=ctx['spec'];return {'subject':ctx['request']['subject'],'contract_sha256':ctx['kernel']['contract_sha256'],'components':len(c['components']),'logical_components':c['logical'],'stages':ctx['stages'],'clock':ctx['clock'],'coordinates_to_studs':ctx['coordinates'],'blockers':ctx['blockers'],'unmapped_kernel_requirements':ctx['uncovered'],'techniques':{s['id']:techniques.resolve(s['techniques']) for s in d['sections']},'status':'specification_only','production_accepted':False}


def toolkit_hash():
    # Include all imported native algorithms, the worker, and the shared runtime/interop boundary.
    mapping=kernel.read(PACKAGE/'knowledge/integration.json')['modules'];paths={ROOT / p['target'] for p in mapping.values() if p['target'].endswith('.py')}
    paths.update(PACKAGE.glob('*.py'));paths.update((ROOT/'fabrication_engine').glob('*.py'));paths.update((ROOT/'assets/fonts').glob('*.ttf'));paths.update([PACKAGE/'knowledge/techniques.json',PACKAGE/'knowledge/integration.json',ROOT/'blender/studio_construction_worker.py',ROOT/'blender_runtime.py',ROOT/'settings.py',ROOT/'visual_asset_engine/modeling/native_host.py',ROOT/'production_engine/kernel.py',ROOT/'production_engine/craftsmanship.py',ROOT/'production_engine/design_exploration.py',ROOT/'production_engine/methodology.py',ROOT/'production_engine/art_direction.py',ROOT/'production_engine/reference_landmarks.py']);paths.update((ROOT/'visual_asset_engine/interoperability').glob('*.py'));paths.update(ROOT/p for p in ('visual_asset_engine/modeling/foundation.py','visual_asset_engine/modeling/topology_transfer.py','rigging_engine/foundation_native.py','rigging_engine/native_reconstruction.py','rigging_engine/native_rebind.py','rigging_engine/native_garment.py','blender/studio_foundation_worker.py','visual_asset_engine/modeling/native_edit.py','visual_asset_engine/modeling/sculpt.py','rigging_engine/surface_fit.py','rigging_engine/sculpt_authoring.py','character_engine/geometry.py'))
    return canonical({p.relative_to(ROOT).as_posix():digest(p) for p in sorted(paths)})


def scan(root,exclude=('manifest.json',)):
    root=Path(root);require(root.is_dir() and not root.is_symlink(),'Invalid candidate directory');out={};size=0
    for p in sorted(root.rglob('*')):
        require(not p.is_symlink(),'Candidate contains symlink')
        if p.is_dir():continue
        require(p.is_file(),'Candidate contains nonregular member');size+=p.stat().st_size;require(size<=MAX_BYTES,'Candidate exceeds bounded evidence size')
        name=p.relative_to(root).as_posix()
        if name not in exclude:out[name]=digest(p)
    return out


def snapshot_inputs(ctx,stage):
    root=ctx['root'];inputs=stage/'inputs';inputs.mkdir();originals={ctx['request_path']:digest(input_file(root,ctx['request_path'])),ctx['spec_path']:digest(input_file(root,ctx['spec_path']))}
    # Source paths are relative to the specification; preserve that layout in the native input snapshot.
    for n,p in ctx['inputs'].items():
        src=input_file(root,p);h=digest(src);dest=rel(inputs,n);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest);require(digest(dest)==h,'Construction input changed while copying');originals[p]=h
    write(inputs/'specification.json',ctx['spec']);shutil.copyfile(input_file(root,ctx['request_path']),stage/'request.json');shutil.copyfile(input_file(root,ctx['spec_path']),stage/'original_specification.json')
    require(digest(stage/'request.json')==originals[ctx['request_path']] and digest(stage/'original_specification.json')==originals[ctx['spec_path']],'Construction request/spec changed during snapshot')
    require(kernel.read(stage/'request.json')==ctx['request'] and spec.normalize(kernel.read(stage/'original_specification.json'))==ctx['spec'],'Construction request/spec changed since validation')
    c,files,stages,blockers=spec.validate(inputs,ctx['spec']);require(c==ctx['compiled'] and files==sorted(ctx['inputs']) and stages==ctx['stages'] and blockers==ctx['blockers'],'Snapshot differs from validated inputs')
    return originals,scan(inputs,exclude=())


def native_worker(stage,job,timeout):
    from visual_asset_engine.modeling.native_host import command
    from blender_runtime import executable_identity,require_version,run_native
    args=command();args.insert(1,'--background');identity=executable_identity(args[0]);exe=Path(identity['executable']);binary=digest(exe)
    request=stage/'worker_request.json';write(request,job)
    try:
        with (stage/'blender.log').open('w',encoding='utf8') as log:
            run_native(args+['--python-exit-code','1','--python',str(ROOT/'blender/studio_construction_worker.py'),'--',str(request)],cwd=stage,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,check=True)
        require(digest(exe)==binary,'Configured Blender binary changed during construction')
        receipt=kernel.read(stage/'native_receipt.json');require_version(receipt['runtime']);require(receipt['runtime']==identity['version'],'Native runtime differs from configured executable')
        return {'version':identity['version'],'sha256':binary}
    finally:request.unlink(missing_ok=True)


def checks_for(d,c,stage,stages):
    checks={r['id']:r['test'] for r in d['requirements'] if r['mandatory'] and STAGES.index(r['stage'])<=STAGES.index(stage)}
    checks.update(techniques.obligations(d['sections'],stage,stages))
    if 'transcript' in c['timeline'].get('audio',{}) and stage in ('performance','final'):checks['timeline:dialogue']='Inspect actual audio and transcript; confirm frame mapping and visible performance.'
    return checks


def validate_native(stage,local_stage,d,c,runtime):
    from blender_runtime import require_version
    receipt=evidence.validate_output(stage,local_stage);require_version(receipt['runtime']);require(receipt['runtime']==runtime['version'] and receipt['coordinate_space']=='metre','Native receipt runtime/coordinate mismatch');kernel.sha(runtime['sha256']);kernel.sha(receipt['geometry_sha256']);require(receipt['scene_sha256']==canonical(c['source']),'Native output belongs to a different scene')
    cams=rows(c['source']['cameras'],'cameras');require(set(receipt['views'])==set(cams) and all(receipt['views'][k]['size']==v['size'] and receipt['views'][k]['frame']==v.get('frame',c['timeline']['start']) for k,v in cams.items()),'Camera receipt differs from plan')
    require(receipt['export_glb']==(local_stage=='final' and d.get('export_glb',False)),'Export receipt mismatch');require(bool(receipt['sequence'])==(local_stage=='final' and d['render'].get('sequence',False)),'Sequence receipt mismatch')
    state=receipt['state']
    expected_objects={r['id']:c['logical'].get(r['id'],[r['id']]) for r in c['components'] if STAGES.index(r.get('stage','structure'))<=STAGES.index(local_stage)}
    expected_parts={n for v in expected_objects.values() for n in v}
    expected_objects.update({k:v for k,v in c['logical'].items() if set(v)<=expected_parts})
    require(state['objects']==expected_objects,'Native logical component receipt mismatch')
    expected_rigs={r['id'] for r in c['source'].get('rigs',[]) if STAGES.index(local_stage)>=STAGES.index('performance')}
    expected_aux={n for c in c['components'] if c['kind']=='donor' and 'native' in c and STAGES.index(c.get('stage','structure'))<=STAGES.index(local_stage) for n in [*c['native']['auxiliaries'].values(),c['native']['anchor']]}
    require(set(state['rigs'])==expected_rigs and expected_parts|expected_rigs|expected_aux==set(state['component_ids']),'Missing or unexpected stable component identity')
    require(all(k==v for k,v in state['component_ids'].items()),'Stable component identity changed')
    if receipt['sequence']:
        seq=receipt['sequence'];require(all(seq[k]==c['timeline'][k] for k in ('start','end','fps')) and all(x['camera']==camera_at(c['timeline'],cams,x['frame']) and evidence.png_ok(file(stage,x['file']))==d['render']['size'] for x in seq['frames']),'Sequence differs from authored diagnostic camera/clock/size')
    report=kernel.read(stage/'reopened.json');require(report.get('errors')==[] and kernel.read(stage/'geometry.json').get('errors')==[],'Native errors present despite summary');require(report.get('dialogue')==dialogue_evidence(c['timeline'],stage/'inputs'),'Native dialogue differs from registered inputs')
    if c.get('edited'):
        expected={n:{'evidence':v['evidence'],'pass':True} for n,v in c['edited'].items() if n in expected_objects}
        require(report.get('edited')==expected and kernel.read(stage/'geometry.json').get('edited')==expected,'Missing or inconsistent native foundation editing evidence')
    for r in d['requirements']:
        if r['mandatory'] and STAGES.index(r['stage'])<=STAGES.index(local_stage):
            for a in r.get('assertions',[]):require(assertions.check(a,r['component'],report),'Native assertion failed '+r['id'])
    return receipt


def candidate_path(root,subject,run_id):
    identifier(subject);identifier(run_id);return rel(root,f'{STORE}/{subject}/{run_id}')


def build(root,request_path,stage,run_id,*,timeout=1800,allow_trusted_scripts=False,_trial=None):
    root=Path(root).resolve();identifier(run_id);require(type(timeout) is int and 1<=timeout<=86400,'Invalid native timeout')
    with kernel.locked(root):
        require(not (root/'release.json').exists(),'Released production is immutable');ctx=load_request(root,request_path);d=ctx['spec'];c=ctx['compiled'];subject=ctx['request']['subject'];
        if _trial is not None:
            from production_engine import design_exploration as X
            exploration=X.authorize(root,ctx,_trial,stage)
        else:exploration=None
        if _trial is None and 'progressive' in ctx['kernel']['contract']:
            from production_engine.progressive_design import subject as design_subject
            require(design_subject(ctx['kernel']['contract'],subject)['route']=='construct','Reuse subject cannot start an undeclared construction route')
            require('craftsmanship' in ctx['kernel']['contract'] and kernel.status(root)['gates']['engineer'],'Complete progressive engineering and compiled craftsmanship before native manufacturing')
        if _trial is None and 'craftsmanship' in ctx['kernel']['contract']:
            from production_engine.craftsmanship import current_plan
            current_plan(root,subject,request_path)
        require(not ctx['blockers'],'; '.join(ctx['blockers']));require(stage in ctx['stages'],'Stage is not applicable');require(not d.get('trusted_scripts') or allow_trusted_scripts is True,'Trusted custom Python requires explicit execution authorization')
        if stage=='final' and d['purpose']=='animation':require(c['source'].get('rigs') or any(a['kind']=='motion' for r in d['requirements'] if r['mandatory'] for a in r.get('assertions',[])),'Animation requires authored rig or declared custom performance')
        out=candidate_path(root,subject,run_id) if exploration is None else rel(root,f'{TRIALS}/{subject}/{run_id}');require(not out.exists(),'Construction candidate ID already exists');out.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.construction-',dir=out.parent) as temp:
            work=Path(temp)/'candidate';work.mkdir();originals,inputs=snapshot_inputs(ctx,work);tk=toolkit_hash();status='failed';runtime=None;error=None
            try:
                runtime=native_worker(work,{'operation':'build','snapshot':str(work/'inputs'),'output':str(work),'stage':stage},timeout)
                receipt=validate_native(work,stage,d,c,runtime)
                if receipt['sequence'] and d['render'].get('movie'):write(work/'movie.json',encode(c['timeline'],work/'frames',work/'inputs',work/'movie.mp4'))
                require(scan(work/'inputs',exclude=())==inputs,'Native execution changed source snapshot');require(all(digest(input_file(root,p))==h for p,h in originals.items()),'Original construction inputs changed');require(toolkit_hash()==tk,'Construction toolkit changed during run');s,_=kernel.load(root);require(s['contract_sha256']==ctx['kernel']['contract_sha256'] and s['generation']==ctx['kernel']['generation'],'Production contract/state changed during construction');kernel.authority_current(root,s['contract'],s['native_metadata_sha256'],s['native_reference_sha256']);status='construction_candidate'
            except (ValueError,OSError,RuntimeError,KeyError,TypeError,IndexError,ImportError,subprocess.SubprocessError,SystemExit) as exc:
                error=str(exc) or type(exc).__name__;(work/'failure.txt').write_text(error+'\n',encoding='utf8')
            manifest={'schema':BUNDLE,'subject':subject,'run':run_id,'stage':stage,'status':status,'contract_sha256':ctx['kernel']['contract_sha256'],'generation':ctx['kernel']['generation'],'request_path':request_path,'spec_path':ctx['spec_path'],'originals':originals,'snapshot_files':inputs,'toolkit_sha256':tk,'clock':ctx['clock'],'coordinates_to_studs':ctx['coordinates'],'requirement_map':ctx['request']['requirement_map'],'review_obligations':checks_for(d,c,stage,ctx['stages']),'runtime':runtime,'error':error,'files':scan(work),'production_accepted':False}
            if exploration is not None:manifest['exploration']=exploration
            write(work/'manifest.json',manifest);require(not out.exists(),'Construction destination appeared');work.rename(out)
        manifest_sha=digest(out/'manifest.json')
        # Craftsmanship registers candidate provenance in the same locked kernel transaction.
        # A filesystem-only candidate, including an interrupted orphan, cannot satisfy a craft gate.
        if exploration is not None:
            s,_=kernel.load(root)
            require(s['contract_sha256']==ctx['kernel']['contract_sha256'] and s['generation']==ctx['kernel']['generation'],'Kernel changed before trial registration')
            kernel._event(s,'engineering_trial_recorded',subject=subject,run=run_id,status=status,manifest_sha256=manifest_sha,exploration=exploration)
            kernel._save(root,s)
        elif 'craftsmanship' in ctx['kernel']['contract']:
            s,_=kernel.load(root)
            require(s['contract_sha256']==ctx['kernel']['contract_sha256'] and s['generation']==ctx['kernel']['generation'],'Kernel changed before candidate registration')
            kernel._event(s,'construction_candidate_recorded',subject=subject,run=run_id,status=status,manifest_sha256=manifest_sha,plan_sha256=kernel.canonical(s['contract']['craftsmanship']['plans'][subject]))
            kernel._save(root,s)
        return {'path':out.relative_to(root).as_posix(),'status':status,'error':error,'production_accepted':False,'manifest_sha256':manifest_sha,'generation':kernel.load(root)[0]['generation']}


def adopt_trial(root,subject,trial,run_id,generation):
    """Promote only a winning, current engineering trial after ordinary engineering approval."""
    from production_engine import design_exploration as X, progressive as F, craftsmanship as C, design_selection as D
    root=Path(root).resolve();identifier(subject);identifier(trial);identifier(run_id)
    with kernel.locked(root):
        s,g=kernel.load(root);kernel._generation(s,generation);require(not (root/'release.json').exists(),'Released production is immutable')
        require(kernel._view(root,s,g)['gates']['engineer'],'Complete progressive engineering before trial adoption')
        sub=next(x for x in F.policy(s)['design']['subjects'] if x['id']==subject);require(sub['route']=='construct','Only the selected constructed subject can adopt a trial')
        plan=C.current_plan(root,subject,sub['request']);D.proof(root,s)
        comparison,_=F._artifact(root,s,'design_selection');row=comparison['review']['subjects'][subject];route=row['selection'];require(route in ('adapt','construct') and trial in row['alternatives'][route].get('trials',[]),'Only a reviewed trial of the winning route may be adopted')
        proof=X.trial_proof(root,s,subject,trial);require(proof['request']==sub['request'] and proof['route']==route,'Trial does not match selected construction specification')
        decision=comparison['dependencies'][subject]['exploration'];require(decision.get('selected_run')==trial or (not decision.get('floor',{}).get('required') and X.review_proof(root,s,subject,proof)['disposition']=='viable'),'Only the exact artistically approved winning trial may be adopted')
        src=rel(root,f'{TRIALS}/{subject}/{trial}');dest=candidate_path(root,subject,run_id);require(not dest.exists() and not dest.is_symlink(),'Construction candidate ID already exists');dest.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.adopt-',dir=dest.parent) as tmp:
            stage=Path(tmp)/'candidate';shutil.copytree(src,stage);m=kernel.read(stage/'manifest.json');require(scan(stage)==m['files'] and digest(stage/'manifest.json')==proof['manifest_sha256'],'Trial changed during adoption');m.pop('exploration');m.update(run=run_id,contract_sha256=s['contract_sha256'],generation=s['generation'],engineering_trial_sha256=proof['manifest_sha256']);write(stage/'manifest.json',m);stage.rename(dest)
        # The ordinary construction verifier and M1–M5 review remain authoritative.
        try:
            v=verify(root,subject,run_id);require(v['current'] and v['status']=='construction_candidate','Adopted trial is stale')
        except BaseException:
            shutil.rmtree(dest);raise
        kernel._event(s,'construction_candidate_recorded',subject=subject,run=run_id,status='construction_candidate',manifest_sha256=v['manifest_sha256'],plan_sha256=kernel.canonical(plan),engineering_trial_sha256=proof['manifest_sha256']);kernel._save(root,s)
        return {'path':dest.relative_to(root).as_posix(),'status':'construction_candidate','manifest_sha256':v['manifest_sha256'],'generation':s['generation'],'production_accepted':False}


def verify(root,subject,run_id,*,_trial=False):
    root=Path(root);p=rel(root,f'{TRIALS}/{identifier(subject)}/{identifier(run_id)}') if _trial else candidate_path(root,subject,run_id);m=kernel.read(file(p,'manifest.json'));require(m['schema']==BUNDLE and m['subject']==subject and m['run']==run_id and m['stage'] in STAGES and m['status'] in ('failed','construction_candidate') and m['production_accepted'] is False,'Invalid candidate manifest');require(('exploration' in m)==_trial,'Wrong candidate authority');require(scan(p)==m['files'],'Construction candidate files changed or are missing')
    require(scan(p/'inputs',exclude=())==m['snapshot_files'],'Construction snapshot changed');kernel.sha(m['contract_sha256']);kernel.sha(m['toolkit_sha256']);require(type(m['generation']) is int and m['generation']>=1,'Invalid candidate generation');d=spec.normalize(kernel.read(p/'original_specification.json'));require(kernel.read(p/'inputs/specification.json')==d,'Normalized snapshot differs from original specification');request=kernel.read(p/'request.json');require(request['schema']==SCHEMA and request['specification']==m['spec_path'] and request['subject']==subject and request['requirement_map']==m['requirement_map'] and coordinates.validate(request['coordinates'])==m['coordinates_to_studs'],'Candidate metadata differs from request');c,inputs,stages,blockers=spec.validate(p/'inputs',d);require(m['stage'] in stages and not blockers,'Invalid historical specification');require(m['review_obligations']==checks_for(d,c,m['stage'],stages),'Review obligations changed');require(set(m['snapshot_files'])==set(inputs)|{'specification.json'},'Unexpected snapshot member');expected_originals={m['request_path']:digest(p/'request.json'),m['spec_path']:digest(p/'original_specification.json')};expected_originals.update({(Path(m['spec_path']).parent/n).as_posix():m['snapshot_files'][n] for n in inputs});require(m['originals']==expected_originals,'Original input fingerprint mapping differs from snapshot')
    if m['status']=='construction_candidate':
        require(m['error'] is None and isinstance(m['runtime'],dict) and set(m['runtime'])=={'version','sha256'},'Candidate lacks native success receipt');validate_native(p,m['stage'],d,c,m['runtime'])
        if m['stage']=='final' and d['render'].get('movie'):require(kernel.read(file(p,'movie.json'))['sha256']==digest(file(p,'movie.mp4')),'Diagnostic movie changed')
    else:require(isinstance(m['error'],str) and bool(m['error'].strip()) and 'failure.txt' in m['files'],'Failed candidate missing failure record')
    stale=[]
    try:
        ctx=load_request(root,m['request_path'])
        if _trial:
            from production_engine import design_exploration as X
            require(X.identity(ctx['kernel'],subject)==m['exploration']['context_sha256'],'Trial source/design context changed')
        else:
            require(not any(e.get('event')=='amend' and subject in e.get('replaced_foundations',[]) and e['generation']>m['generation'] for e in ctx['kernel']['history']),'Construction foundation replaced; verify a newly manufactured candidate')
            if ctx['kernel']['contract_sha256']!=m['contract_sha256']:
                from production_engine.craftsmanship import compatible_contract
                require(compatible_contract(ctx['kernel'],m['contract_sha256'],subject),'Production contract changed')
        require(ctx['clock']==m['clock'] and ctx['request']==request,'Current request or clock changed');require(all(digest(input_file(root,n))==h for n,h in m['originals'].items()),'Current authored inputs changed');require(toolkit_hash()==m['toolkit_sha256'],'Toolkit changed')
    except (ValueError,OSError,KeyError,TypeError) as exc:stale.append(str(exc))
    return {'path':p.relative_to(root).as_posix(),'status':m['status'],'current':not stale,'stale_reasons':stale,'error':m['error'],'manifest_sha256':digest(p/'manifest.json'),'review_obligations':m['review_obligations'],'production_accepted':False,'verification_scope':'file and native receipt consistency; not fresh native reinspection or artistic acceptance'}


def review_evidence(root,subject,run_id,record):
    """Validate review input for later kernel adoption. Does not confer acceptance."""
    v=verify(root,subject,run_id);require(v['status']=='construction_candidate' and v['current'],'Review requires a current native candidate');p=candidate_path(root,subject,run_id);m=kernel.read(p/'manifest.json');fields(record,('reviewer','observation','evidence','checks','remaining','manifest_sha256'),label='construction review input');require(record['manifest_sha256']==v['manifest_sha256'],'Review refers to another candidate');spec.text(record['reviewer']);spec.text(record['observation']);require(isinstance(record['evidence'],list) and record['evidence'] and all(n in m['files'] for n in record['evidence']),'Review must cite candidate outputs');require(isinstance(record['checks'],dict) and set(record['checks'])==set(m['review_obligations']),'Review missing specialist checks');[spec.text(x) for x in record['checks'].values()];require(isinstance(record['remaining'],list),'Remaining findings must be a list');[spec.text(x) for x in record['remaining']]
    required={'clay_sheet.png',*[x['file'] for x in kernel.read(file(p,'views.json')).values()]}
    if STAGES.index(m['stage'])>=STAGES.index('surface'):required.add('shaded_sheet.png')
    if 'movie.mp4' in m['files']:required.add('movie.mp4')
    elif 'sequence.json' in m['files']:required.add('sequence.json')
    require(required<=set(record['evidence']),'Review must cite every named view and requested motion artifact');return {'candidate':v,'review_input':record,'review_record_valid':True,'production_accepted':False}


def package(root,subject,run_id,destination):
    v=verify(root,subject,run_id);p=candidate_path(root,subject,run_id);destination=Path(destination).resolve();require(not destination.exists() and not destination.is_relative_to(Path(root).resolve()),'Choose a fresh ZIP outside the production project')
    m=kernel.read(p/'manifest.json');names=sorted(m['files']);from urllib.parse import quote
    links=''.join(f'<li><a href="candidate/{quote(n)}">{html.escape(n)}</a></li>' for n in names)
    gallery=''.join(f'<figure><img style="max-width:420px;width:100%" src="candidate/{quote(n)}" alt="{html.escape(n,quote=True)}"><figcaption>{html.escape(n)}</figcaption></figure>' for n in names if n.startswith('view_') and n.endswith('.png') or n in ('clay_sheet.png','shaded_sheet.png'))
    model='candidate/model.glb' if v['status']=='construction_candidate' and v['current'] and 'model.glb' in names else ''
    index=f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Studio construction diagnostic</title><link rel="stylesheet" href="viewer/report.css"><script type="importmap">{{"imports":{{"three":"./viewer/vendor/three.module.js","three/addons/":"./viewer/vendor/addons/"}}}}</script></head><body><main><h1>Unaccepted construction diagnostic</h1><p>{html.escape(subject)} / {html.escape(run_id)} — {html.escape(v['status'])}; current: {v['current']}. This is not a production release.</p>{gallery}<div id="viewer" data-model="{model}"><p id="viewer-status">Optional diagnostic model viewer</p></div><div class="viewer-controls"><button data-action="left">Left</button><button data-action="right">Right</button><button data-action="reset">Reset</button></div><ul>{links}</ul></main><script type="module" src="viewer/viewer.js"></script></body></html>'''
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.construction-package-',dir=destination.parent) as tmp:
        zpath=Path(tmp)/'candidate.zip'
        with zipfile.ZipFile(zpath,'x',compression=zipfile.ZIP_DEFLATED) as z:
            for n in ['manifest.json',*names]:z.write(file(p,n) if (p/n).stat().st_size else p/n,'candidate/'+n)
            z.writestr('index.html',index);z.writestr('status.json',json.dumps(v,indent=2));
            for q in sorted((PACKAGE/'knowledge/viewer').rglob('*')):
                if q.is_file():z.write(q,'viewer/'+q.relative_to(PACKAGE/'knowledge/viewer').as_posix())
        with zipfile.ZipFile(zpath) as z:require(z.testzip() is None,'Diagnostic package CRC failure')
        require(verify(root,subject,run_id)['manifest_sha256']==v['manifest_sha256'],'Candidate changed during packaging');require(not destination.exists(),'Package destination appeared');zpath.rename(destination)
    return v


def transcribe(root,request_path,audio,output,model,device,language,trusted_model):
    from audio_tools.construction_dialogue import prepare
    with kernel.locked(root):
        ctx=load_request(root,request_path);base=input_file(root,ctx['spec_path']).parent;dest=rel(base,output);require(dest.relative_to(root).as_posix().split('/')[0] not in (STORE,BRIDGE,TRIALS,'engineering_inspections',kernel.STORE) and dest.relative_to(root).as_posix() not in {x['path'] for x in ctx['kernel']['contract']['authority']['sources']},'Cannot overwrite protected source');return prepare(base,ctx['spec'],audio,output,model,device,language,trusted_model=trusted_model)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='action',required=True)
    q=sub.add_parser('catalog');q.add_argument('technique',nargs='?')
    for action in ('validate','build','trial','transcribe'):
        q=sub.add_parser(action);q.add_argument('project');q.add_argument('request')
        if action in ('build','trial'):q.add_argument('stage',choices=STAGES);q.add_argument('run');q.add_argument('--timeout',type=int,default=1800);q.add_argument('--allow-trusted-scripts',action='store_true')
        if action=='trial':q.add_argument('--generation',type=int,required=True);q.add_argument('--route',choices=('adapt','construct'),required=True);q.add_argument('--donor',type=Path);q.add_argument('--hypothesis',required=True)
        if action=='transcribe':q.add_argument('audio');q.add_argument('output');q.add_argument('--model',required=True);q.add_argument('--device',required=True,choices=('cpu','cuda'));q.add_argument('--language',default='auto');q.add_argument('--trusted-model',action='store_true')
    for action in ('inspect','inspect-trial','review-input','package','bridge'):
        q=sub.add_parser(action);q.add_argument('project');q.add_argument('subject');q.add_argument('run')
        if action=='review-input':q.add_argument('record')
        if action=='package':q.add_argument('output')
        if action=='bridge':q.add_argument('revision');q.add_argument('rights');q.add_argument('--timeout',type=int,default=1800)
    q=sub.add_parser('trial-review-template');q.add_argument('project');q.add_argument('subject');q.add_argument('run')
    q=sub.add_parser('review-trial');q.add_argument('project');q.add_argument('subject');q.add_argument('run');q.add_argument('input',type=Path);q.add_argument('--generation',type=int,required=True)
    q=sub.add_parser('adopt-trial');q.add_argument('project');q.add_argument('subject');q.add_argument('trial');q.add_argument('run');q.add_argument('--generation',type=int,required=True)
    q=sub.add_parser('inspect-reuse');q.add_argument('project');q.add_argument('subject');q.add_argument('run');q.add_argument('asset',type=Path);q.add_argument('--generation',type=int,required=True);q.add_argument('--timeout',type=int,default=1800)
    a=p.parse_args(argv)
    if a.action=='catalog':result=techniques.CATALOG[a.technique] if a.technique else techniques.CATALOG
    else:
        root=project(a.project)
        if a.action=='validate':result=describe(load_request(root,a.request))
        elif a.action=='build':result=build(root,a.request,a.stage,a.run,timeout=a.timeout,allow_trusted_scripts=a.allow_trusted_scripts)
        elif a.action=='trial':result=build(root,a.request,a.stage,a.run,timeout=a.timeout,allow_trusted_scripts=a.allow_trusted_scripts,_trial={'generation':a.generation,'route':a.route,'donor':kernel.read(a.donor) if a.donor else None,'hypothesis':a.hypothesis})
        elif a.action in ('trial-review-template','review-trial'):
            from production_engine import design_exploration as X
            result=X.trial_review_template(root,a.subject,a.run) if a.action=='trial-review-template' else X.register_trial_review(root,a.subject,a.run,a.generation,kernel.read(a.input))
        elif a.action=='adopt-trial':result=adopt_trial(root,a.subject,a.trial,a.run,a.generation)
        elif a.action=='inspect-reuse':
            from production_engine import design_exploration as X
            result=X.inspect_registry(root,a.subject,a.run,kernel.read(a.asset),a.generation,a.timeout)
        elif a.action=='inspect-trial':
            from production_engine import design_exploration as X
            result=X.trial_proof(root,kernel.load(root)[0],a.subject,a.run,historical=True)
        elif a.action=='inspect':result=verify(root,a.subject,a.run)
        elif a.action=='review-input':result=review_evidence(root,a.subject,a.run,kernel.read(a.record))
        elif a.action=='package':result=package(root,a.subject,a.run,a.output)
        elif a.action=='bridge':
            from .bridge import capture
            result=capture(root,a.subject,a.run,a.revision,kernel.read(a.rights),a.timeout)
        else:result=transcribe(root,a.request,a.audio,a.output,a.model,a.device,a.language,a.trusted_model)
    print(json.dumps(result,indent=2,ensure_ascii=False));return 2 if result.get('status')=='failed' or result.get('blockers') or result.get('current') is False else 0
