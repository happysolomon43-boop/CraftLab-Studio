"""Evidence-bound creative elevation. Authored observations are not automated taste.
Candidate snapshots are immutable-by-contract, and unresolved findings survive revisions.
"""
from pathlib import Path
import shutil,tempfile,subprocess
from . import kernel as K, progressive_native as N
from reference_engine.common import digest,write,identifier

AXES=('story','performance','face_speech','character_continuity','objects','environment','camera','light_look','motion_physics','sound','editorial','technical')
CRITICS={'technical_director':('technical','motion_physics'),'continuity_supervisor':('character_continuity',),'cinematographer':('camera','light_look'),'production_designer':('objects','environment'),'acting_coach':('performance','face_speech'),'sound_mixer':('sound',),'story_editor':('story','editorial')}
CAUSES={'source':'understand','design':'engineer','foundation':'manufacture','structure':'manufacture','refinement':'manufacture','surface':'manufacture','function':'manufacture','fit':'integrate','performance':'integrate','camera':'realize','light':'realize','sound':'realize','editorial':'realize','technical':'realize'}


def events(s,name):return [e for e in s['history'] if e['event']==name]

def _read(root,e):
    p=K.safe_file(root,e['path']);K.need(digest(p)==e['sha256'],'Elevation record changed');return K.read(p)

def _video_hash(p):
    # Decoded pixels, not container metadata. Full-stream hash for comparison.
    return subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(p),'-map','0:v:0','-pix_fmt','rgb24','-f','hash','-hash','sha256','-'],check=True,capture_output=True,text=True).stdout.strip()

def _audio_hash(p,present):
    from reference_engine.render import audio_hash
    return audio_hash(p) if present else None

# Each axis has its own observable input controls. A different reviewer note,
# unused field or unrelated shot cannot prove a local artistic experiment.
AXIS_CONTROLS={
    'story':('shots','do','place','props','set','sfx','sound_cues','editorial','requirements','requirement_bindings'),
    'performance':('do','motion','place','articulated','articulation','life','cast','facial','requirement_bindings'),
    'face_speech':('facial','motion','do','articulated','cast','wardrobe','requirement_bindings'),
    'character_continuity':('cast','characters','place','wardrobe','outfit_assets','articulated','requirements','requirement_bindings'),
    'objects':('props','do','motion','physics','requirements','requirement_bindings'),
    'environment':('set','props','life','place','cinematic','requirements','requirement_bindings'),
    'camera':('shots','camera','cinematic'),
    'light_look':('cinematic','look','lighting','grade','set','requirements','requirement_bindings'),
    'motion_physics':('physics','motion','articulated','articulation','do','place','props','requirements','requirement_bindings'),
    'sound':('sfx','sound_cues','audio','sound','ambience','music','dialogue'),
    'editorial':('shots','editorial','transition','transitions','sfx','sound_cues','audio'),
    'technical':('cinematic','shots','requirements','requirement_bindings','physics','articulated','props','set'),
}


def _interval_media(path,c,interval,fps,axis):
    a,z=interval
    def decode(args):
        return subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(path),*args,'-f','hash','-hash','sha256','-'],check=True,capture_output=True,text=True).stdout.strip()
    video=decode(['-map','0:v:0','-vf',f'trim=start_frame={a}:end_frame={z},setpts=PTS-STARTPTS','-pix_fmt','rgb24','-threads','1']) if axis!='sound' else None
    audio=None
    if c['audio'] is not None and axis in ('sound','editorial','story','technical'):
        # Use the canonical film clock and a common sample clock for comparisons.
        lo,hi=round(a*48000/fps),round(z*48000/fps)
        audio=decode(['-map','0:a:0','-af',f'aresample=48000,atrim=start_sample={lo}:end_sample={hi},asetpts=PTS-STARTPTS','-c:a','pcm_s32le'])
    return {'video':video,'audio':audio}


def _axis_inputs(base,c,axis,interval,*,raw=False):
    plan=K.read(K.safe_file(base,'plan.json'));d=c['design'];a,z=interval;fields=AXIS_CONTROLS[axis];out={}
    # Only intersecting beats, and only their native artistic controls.
    for i,b in enumerate(d['beats']):
        lo,hi=b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1]
        if max(lo,a)>=min(hi,z):continue
        native=plan['beats'][i]
        for key in fields:
            if key in native:out[f'beat/{i}/{key}']=native[key]
            if key in ('cast','characters','audio','sound_cues','editorial','requirements','requirement_bindings','cinematic') and key in plan:
                value=plan[key]
                if key in ('requirements','requirement_bindings') and isinstance(value,list):value=[r for r in value if not isinstance(r,dict) or max(a,r.get('start_frame',a))<min(z,r.get('end_frame',z))]
                if key=='cast' and isinstance(value,dict) and isinstance(native.get('place'),dict):value={k:v for k,v in value.items() if k in native['place']}
                out['plan/'+key]=value
    if 'cinematic' in fields and 'cinematic.json' in c['files']:
        value=K.read(K.safe_file(base,'cinematic.json'))
        # Cinematic controls are actual authored inputs; exclude unrelated render
        # settings when the question is artistic rather than technical.
        keys={'camera':('camera','focus','dof','motion_blur'),'light_look':('lighting','materials','grade','grade_adjust','atmosphere','view_transform'),'environment':('lighting','materials','atmosphere'),'technical':tuple(value)}.get(axis,())
        for i,b in enumerate(d['beats']):
            lo,hi=b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1]
            if max(lo,a)>=min(hi,z):continue
            from cinematic_engine.config import resolve
            actual=resolve(value.get('defaults',{}),value.get('shots',{}).get(str(plan['beats'][i].get('shot_id',i)),{}))
            for key in keys:
                if key in actual:out[f'cinematic/{i}/{key}']=actual[key]
    if axis in ('sound','editorial','story'):
        direction=K.read(K.safe_file(base,'direction.json'))
        for key in (('sound_design','audio_bridges') if axis=='sound' else ('transitions','audio_bridges')):
            if key in direction:out['direction/'+key]=direction[key]
    if axis in ('objects','environment','character_continuity','face_speech','performance','motion_physics','technical'):
        kinds={'objects':{'prop'},'environment':{'set','prop'},'character_continuity':{'character','articulated_rig'},'face_speech':{'character','articulated_rig'},'performance':{'character','articulated_rig'},'motion_physics':{'prop','character','articulated_rig','effect'},'technical':{'prop','character','articulated_rig','effect','set'}}[axis]
        subs={v['id']:v for v in d['subjects']};ids={v['subject'] for v in d['instances'] if max(a,v['interval'][0])<min(z,v['interval'][1]) and subs[v['subject']]['kind'] in kinds}
        for sid in ids:out['subject/'+sid]=subs[sid]
    return out if raw else {k:K.canonical(v) for k,v in out.items()}


def experiment_scope(root,s,before,be,test,te,finding,*,allow_unchanged=False):
    from . import progressive as F
    interval=finding['interval'];axis=finding['axis'];fps=F.policy(s)['source']['clock']['fps'];p=K.safe_file(root,be['path']).parent;q=K.safe_file(root,te['path']).parent
    x=_axis_inputs(p,before,axis,interval);y=_axis_inputs(q,test,axis,interval)
    changed={k:[x.get(k),y.get(k)] for k in sorted(x.keys()|y.keys()) if x.get(k)!=y.get(k)}
    K.need(changed,'Experiment needs relevant changed artistic inputs in the affected interval: '+axis)
    old=_interval_media(p/'film.mp4',before,interval,fps,axis);new=_interval_media(q/'film.mp4',test,interval,fps,axis)
    K.need(allow_unchanged or old!=new,'Refinement needs different decoded '+('sound' if axis=='sound' else 'picture or applicable sound')+' in the affected interval')
    return {'axis':axis,'interval':interval,'fps':fps,'changed_inputs':changed,'before':old,'after':new}


def control_footprint(before,after):
    """Identify affected control paths, not an invented artistic-method label.

    Sequence indices are deliberately normalized: retuning the same control on
    another keyframe or adding another value cannot masquerade as escalation.
    """
    out=set()
    def walk(a,b,path):
        if a==b:return
        if isinstance(a,dict) and isinstance(b,dict):
            for k in sorted(a.keys()|b.keys()):walk(a.get(k),b.get(k),path+'/'+k)
        elif isinstance(a,list) and isinstance(b,list):
            for i in range(max(len(a),len(b))):walk(a[i] if i<len(a) else None,b[i] if i<len(b) else None,path+'/*')
        elif isinstance(a,dict) or isinstance(b,dict):
            walk(a if isinstance(a,dict) else {},b if isinstance(b,dict) else {},path)
        elif isinstance(a,list) or isinstance(b,list):
            walk(a if isinstance(a,list) else [],b if isinstance(b,list) else [],path)
        else:out.add(path)
    for key in sorted(before.keys()|after.keys()):
        parts=key.split('/')
        if len(parts)>2 and parts[0] in ('beat','cinematic'):parts[1]='*'
        walk(before.get(key),after.get(key),'/'.join(parts))
    return sorted(out)


def _footprint(root,before,be,test,te,finding):
    p=K.safe_file(root,be['path']).parent;q=K.safe_file(root,te['path']).parent
    return control_footprint(_axis_inputs(p,before,finding['axis'],finding['interval'],raw=True),_axis_inputs(q,test,finding['axis'],finding['interval'],raw=True))


def attempts(root,s,fid=None):
    result=[]
    for e in events(s,'elevation_attempt'):
        if fid is not None and e['finding']!=fid:continue
        r=_read(root,e);K.need(r['finding']==e['finding'] and r['experiment']==e['candidate'],'Experiment review identity mismatch')
        c,ce=candidate(root,s,r['experiment']);b,be=candidate(root,s,r['baseline']);K.need(ce['sha256']==r['experiment_sha256'] and be['sha256']==r['baseline_sha256'],'Experiment review candidate changed')
        result.append({**r,'record_sha256':e['sha256']})
    return result


def review_attempt(root,generation,r):
    """Record unsuccessful or improving actual experiments without closing a finding."""
    from . import progressive as F, art_direction as A
    root=Path(root)
    with K.locked(root):
        s,_=K.load(root);K._generation(s,generation);K.need(not (root/'release.json').exists(),'Released production is immutable')
        K.fields(r,('finding','experiment','outcome','observation','next_action'));A.observation(r['observation'],'experiment assessment');A.observation(r['next_action'],'next corrective action')
        f,closed=_frontier(root,s);fid=r['finding'];K.need(fid in f and fid not in closed,'Experiment requires an open refinement finding');item=f[fid];finding=item['finding']
        before,be=candidate(root,s,item['candidate']);test,te=candidate(root,s,r['experiment']);K.need(test['id']!=before['id'] and before['source_sha256']==test['source_sha256'],'Experiment must be distinct and preserve source authority')
        prior=attempts(root,s,fid);K.need(all(a['experiment']!=test['id'] for a in prior),'Experiment review already registered')
        scope=experiment_scope(root,s,before,be,test,te,finding,allow_unchanged=True);controls=_footprint(root,before,be,test,te,finding);K.need(controls,'Experiment has no identifiable relevant control changes')
        outcome=r['outcome'];K.need(outcome in ('improved','unchanged','regressed','foundation_failure'),'Classify actual experiment outcome');K.need(scope['before']!=scope['after'] or outcome=='unchanged','Identical decoded media cannot demonstrate improvement or regression')
        repeated=bool(prior and prior[-1]['outcome'] in ('unchanged','regressed','foundation_failure') and not (set(controls)-set(prior[-1]['controls'])))
        # Preserve a rejected attempt rather than creating a dead end in which
        # the operator cannot record the failure or proceed to a better method.
        if repeated:K.need(outcome!='improved','Stagnant methodology requires a genuinely different relevant control path, not another parameter variation')
        record={**r,'baseline':before['id'],'baseline_sha256':be['sha256'],'experiment_sha256':te['sha256'],'scope':scope,'controls':controls,'repeat_without_escalation':repeated,'methodology_escalation_required':outcome!='improved','assessment_scope':'verified interval and control changes; authored artistic outcome'}
        return F._register(root,s,'elevation_attempt',F._dir(root,'progressive/elevation/records')/(f'attempt_{s["generation"]+1}.json'),record,finding=fid,candidate=test['id'])


def pending_attempts(root,s):
    """A captured intermediate candidate cannot be silently discarded and repeated."""
    cs=events(s,'elevation_candidate')
    if not cs:return []
    f,closed=_frontier(root,s);last=cs[-1]['candidate'];reviewed={(x['finding'],x['experiment']) for x in attempts(root,s)};pending=[]
    for fid,item in f.items():
        if fid in closed or item['candidate']==last or (fid,last) in reviewed:continue
        # A candidate captured before the finding was opened is its baseline, not an attempt.
        prior,pe=candidate(root,s,item['candidate']);test,te=candidate(root,s,last)
        if te['generation']<=pe['generation'] or prior['source_sha256']!=test['source_sha256']:continue
        if _footprint(root,prior,pe,test,te,item['finding']):pending.append({'finding':fid,'experiment':last})
    return pending


def candidate(root,s,cid):
    identifier(cid);e=N.last_event(s,'elevation_candidate',candidate=cid);K.need(e is not None,'Unregistered elevation candidate: '+cid);r=_read(root,e);K.need(r['id']==cid,'Candidate identity mismatch')
    base=K.safe_file(root,e['path']).parent
    for name,h in r['files'].items():K.need(digest(K.safe_file(base,name))==h,'Archived candidate artifact changed: '+name)
    return r,e

def capture(root,cid,generation):
    from . import progressive as F
    root=Path(root);identifier(cid)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);K.need(not pending_attempts(root,s),'Review or resolve the previous relevant cinematic experiment before capturing another candidate');K.need(K._view(root,s,g)['gates']['realize'],'Complete cinematic candidate required');r,re,pr=F._native_review(root,s);data,ev=N.verify_preview(root,s);p=F.policy(s);base=F._dir(root,'progressive/elevation/candidates');dest=base/cid;K.need(not dest.exists() and not dest.is_symlink(),'Candidate ID already exists')
        with tempfile.TemporaryDirectory(prefix='.candidate-',dir=base) as tmp:
            stage=Path(tmp)/'snapshot';stage.mkdir();files={}
            def add(src,name):
                target=stage/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,target);h=digest(target);K.need(h==digest(src),'Candidate changed during snapshot');files[name]=h
            direction,dr=F._direction(root,s);rehearsal,rh=N.verify_rehearsal(root,s,full=True)
            source_files={'preview.mp4':'film.mp4',p['source']['plan']:'plan.json','creative_direction.json':'direction.json',N.preview_manifest(root,p):'native_manifest.json',pr['report']:'preview_report.json',re['path']:'preview_review.json',dr['path']:'direction_review.json'}
            for name in ('cinematic.json','production_review.json'):
                if (root/name).is_file():source_files[name]=name
            for f in (root/'creative_review/preview').rglob('*'):
                K.need(not f.is_symlink(),'Linked creative review evidence refused')
                if f.is_file():source_files[f.relative_to(root).as_posix()]='creative_review/'+f.relative_to(root/'creative_review/preview').as_posix()
            for src,name in source_files.items():add(K.safe_file(root,src),name)
            for frame,v in data['samples'].items():
                name=f'frames/{frame}.png';add(K.safe_file(root,v['file']),name);source_files[v['file']]=name
            manifest={'schema':'studio-elevation-candidate/v1','id':cid,'design':p['design'],'source_sha256':K.canonical(p['source']),'contract_sha256':s['contract_sha256'],'preview_sha256':ev['report_sha256'],'review_sha256':re['sha256'],'fingerprint':data['fingerprint'],'files':files,'restore_files':source_files,'absent_files':[n for n in ('cinematic.json','production_review.json') if n not in source_files],'events':{k:{x:v for x,v in event.items() if x not in ('event','generation')} for k,event in [('progressive_direction_review',dr),('progressive_rehearsal',rh),('progressive_preview',pr),('progressive_preview_review',re)]},'pixels':_video_hash(stage/'film.mp4'),'audio':_audio_hash(stage/'film.mp4',data['audit']['audio_present'])}
            K.need(data['fingerprint']==N.preview_fingerprint(root,s),'Candidate changed during snapshot');write(stage/'manifest.json',manifest);stage.rename(dest)
        K._event(s,'elevation_candidate',candidate=cid,path=(dest/'manifest.json').relative_to(root).as_posix(),sha256=digest(dest/'manifest.json'));K._save(root,s)
    return {'candidate':cid,'path':str(dest),'generation':s['generation']}

def _current(root,s,cid):
    from . import progressive as F
    c,e=candidate(root,s,cid);p=F.policy(s);r,re,pr=F._native_review(root,s);K.need(c['source_sha256']==K.canonical(p['source']) and c['contract_sha256']==s['contract_sha256'] and c['preview_sha256']==pr['report_sha256'] and c['review_sha256']==re['sha256'],'Elevation candidate is not the current reviewed production');return c,e,r

def _frames(row,a,z):
    fs=row['frames'];K.need(isinstance(fs,list) and fs and len(fs)==len(set(fs)) and all(type(x) is int and a<=x<z for x in fs),'Finding/observation must cite frames inside its interval')

def validate_critique(r,c,primary_reviewer):
    K.fields(r,('candidate','reviewer','source_audit','beats','findings','restraint','playback','audio_review')+(('art_direction',) if 'art_direction' in c['design'] else ()));K.need(r['candidate']==c['id'],'Critique candidate mismatch');K.text(r['reviewer'],'reviewer');K.need(r['reviewer']!=primary_reviewer,'Coverage/critic pass requires a distinct reviewer label');K.text(r['restraint'],'restraint review');K.text(r['playback'],'continuous playback review');K.need(r['audio_review']==('verified_by_listening' if c['audio'] is not None else 'no_source_audio'),'Inspect actual candidate sound')
    d=c['design'];req=K.rows(d['requirements'],'requirements');n=max(b['shots'][-1]['interval'][1] for b in d['beats']);audit=r['source_audit'];K.fields(audit,('method','sources','beats'));K.text(audit['method'],'independent source rescan method');K.need(isinstance(audit['sources'],dict) and audit['sources'],'Source coverage observations required');[K.text(x,'source observation') for x in audit['sources'].values()]
    K.need(isinstance(audit['beats'],list) and len(audit['beats'])==len(d['beats']),'Source audit must cover every beat');K.need(isinstance(r['beats'],list) and len(r['beats'])==len(d['beats']),'Critics must cover every beat')
    findings=K.rows(r['findings'],'findings',2048);referenced=set();scores={}
    if 'art_direction' in d:
        from . import art_direction as A
        deficits=A.assess(r['art_direction'],d['art_direction'],allow_deficit=True)
        for k in deficits:
            K.need(any(f['kind']=='defect' and f.get('art_direction')==k for f in findings.values()),'Art direction deficit requires corrective finding: '+k)
    for fid,f in findings.items():
        K.fields(f,('id','kind','severity','axis','cause','interval','requirements','frames','observation','proposed_action'),('art_direction',));K.need('art_direction' not in f or f['art_direction'] in d.get('art_direction',{}),'Unknown art direction finding');K.need(f['kind'] in ('defect','opportunity','coverage') and f['severity'] in ('critical','major','minor','optional') and f['axis'] in AXES and f['cause'] in CAUSES,'Invalid finding classification');K.need(f['kind']=='opportunity' or f['severity']!='optional','Defects and coverage gaps cannot be optional');K.need(f['kind']!='coverage' or f['cause']=='source','Coverage gap must return to source interpretation');a,z=f['interval'];K.need(type(a) is int and type(z) is int and 0<=a<z<=n,'Finding interval invalid');_frames(f,a,z);K.need(isinstance(f['requirements'],list) and set(f['requirements'])<=set(req),'Unknown finding requirements');K.need(f['requirements'] or f['kind']=='coverage','Finding must bind requirements');K.text(f['observation'],'finding observation');K.text(f['proposed_action'],'proposed correction or elevation')
    for b,auditrow,review in zip(d['beats'],audit['beats'],r['beats']):
        a,z=b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1];K.fields(auditrow,('index','observation','requirements','gaps'));K.need(auditrow['index']==b['index'] and set(auditrow['requirements'])==set(b['requirements']),'Audit must reconcile exact beat coverage');K.text(auditrow['observation'],'independent source observations');K.need(isinstance(auditrow['gaps'],list) and all(x in findings and findings[x]['kind']=='coverage' and max(a,findings[x]['interval'][0])<min(z,findings[x]['interval'][1]) for x in auditrow['gaps']),'Invalid coverage gaps');referenced.update(auditrow['gaps'])
        K.fields(review,('index','heat','heat_reason','axes'));K.need(review['index']==b['index'] and type(review['heat']) is int and 0<=review['heat']<=3,'Invalid beat heat');K.text(review['heat_reason'],'heat rationale');K.need(set(review['axes'])==set(AXES),'All twelve quality axes required');scores[str(b['index'])]={}
        for axis,x in review['axes'].items():
            K.fields(x,('critic','score','frames','observation','opportunity_scan','findings'));K.need(axis in CRITICS.get(x['critic'],()),'Wrong critic discipline');K.need(type(x['score']) is int and 0<=x['score']<=4,'Quality score 0–4 required');_frames(x,a,z);K.text(x['observation'],'actual critique');K.text(x['opportunity_scan'],'positive refinement assessment');K.need(isinstance(x['findings'],list) and all(y in findings and findings[y]['axis']==axis and max(a,findings[y]['interval'][0])<min(z,findings[y]['interval'][1]) for y in x['findings']),'Invalid critic findings');floor=4 if review['heat']==3 and axis in ('performance','camera','light_look') or review['heat']==3 and axis=='face_speech' and any(req[k]['kind']=='performance' for k in b['requirements']) else 3
            if x['score']<floor:K.need(any(findings[y]['kind']=='defect' for y in x['findings']),'Below-floor quality requires a corrective finding');referenced.update(x['findings']);scores[str(b['index'])][axis]={'score':x['score'],'floor':floor}
            else:referenced.update(x['findings']);scores[str(b['index'])][axis]={'score':x['score'],'floor':floor}
    K.need(referenced==set(findings),'Unreferenced finding');return scores

def _frontier(root,s):
    f={};closed={}
    for e in s['history']:
        if e['event']=='elevation_critique':
            r=_read(root,e)
            for x in r['review']['findings']:
                K.need(x['id'] not in f,'Finding IDs are immutable and unique across reviews');f[x['id']]={'finding':x,'candidate':r['review']['candidate']}
        elif e['event']=='elevation_resolution':
            r=_read(root,e);K.need(r['finding'] in f,'Resolution references unknown finding');closed[r['finding']]=r
    return f,closed

def critique(root,generation,r):
    from . import progressive as F
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);c,e,primary=_current(root,s,r['candidate']);scores=validate_critique(r,c,primary['reviewer']);K.need(set(r['source_audit']['sources'])=={x['id'] for x in F.policy(s)['source']['sources']},'Audit every protected source');f,_=_frontier(root,s);K.need(not set(f)&{x['id'] for x in r['findings']},'Use fresh finding IDs; resolve prior findings explicitly');base=F._dir(root,'progressive/elevation/records');return F._register(root,s,'elevation_critique',base/(f'critique_{s["generation"]+1}.json'),{'review':r,'scores':scores,'candidate_sha256':e['sha256']},candidate=c['id'])

def resolve(root,generation,r):
    from . import progressive as F
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);K.fields(r,('finding','candidate','disposition','observation','regression_review','requirements'),('experiment','constraint'));K.text(r['observation'],'comparative observation');K.text(r['regression_review'],'regression review');f,closed=_frontier(root,s);K.need(r['finding'] in f,'Unknown refinement finding');item=f[r['finding']];finding=item['finding'];before,be=candidate(root,s,item['candidate']);after,e,primary=_current(root,s,r['candidate']);K.need(before['source_sha256']==after['source_sha256'],'Comparison crosses protected source');req=K.rows(after['design']['requirements'],'requirements');K.need(isinstance(r['requirements'],list) and set(r['requirements'])<=set(req) and set(finding['requirements'])<=set(r['requirements']),'Resolution must bind all affected requirements');disp=r['disposition'];K.need(disp in ('corrected','improved','disproven','protected_conflict','resource_limited'),'Unknown disposition');K.need(finding['kind']=='opportunity' or disp=='corrected','A defect or coverage gap must be corrected');
        if finding['kind']=='coverage':K.need(set(r['requirements'])-set(K.rows(before['design']['requirements'],'prior requirements')),'Coverage correction must add a previously missing requirement')
        if disp in ('corrected','improved','disproven'):
            test,te=candidate(root,s,r.get('experiment',r['candidate']));K.need(test['source_sha256']==before['source_sha256'],'Experiment crosses source authority');K.need(test['id']!=before['id'] and (test['pixels']!=before['pixels'] or test['audio']!=before['audio']),'Refinement needs materially different decoded picture or sound evidence');K.need(test['fingerprint']['signature']!=before['fingerprint']['signature'] or test['contract_sha256']!=before['contract_sha256'],'Experiment needs changed production inputs');K.need(disp=='disproven' or test['id']==after['id'],'Correction must be present in the current candidate')
            if disp=='disproven':K.need(after['pixels']==before['pixels'] and after['audio']==before['audio'],'Rejected experiment must preserve the previous result')
        else:
            K.need(finding['kind']=='opportunity' and finding['severity']=='optional','Only optional improvements may remain resource/protection limited');c=K.fields(r.get('constraint'),('kind','reference','observation'));K.text(c['observation'],'constraint evidence')
            if disp=='protected_conflict':K.need(c['kind']=='requirement' and c['reference'] in req or c['kind']=='rights' and c['reference']==after['design']['rights'],'Identify actual protected requirement or rights constraint')
            else:K.need(c['kind']=='scope' and c['reference']==after['design']['scope'],'Resource limitation must cite the authorized production scope; not demonstrated saturation')
        record={**r,'candidate_sha256':e['sha256'],'baseline_sha256':be['sha256']}
        if disp in ('corrected','improved','disproven'):
            record['experiment_sha256']=te['sha256'];record['experiment_scope']=experiment_scope(root,s,before,be,test,te,finding)
            history=attempts(root,s,r['finding']);review=next((a for a in history if a['experiment']==test['id']),None)
            if history and disp in ('corrected','improved'):
                K.need(review is not None and review['outcome']=='improved' and history[-1]['experiment']==test['id'],'Resolve stagnation with a current reviewed improvement, not an unreviewed or failed experiment')
                record['attempt_sha256']=review['record_sha256']
            elif review is not None:K.need(review['outcome']!='improved' or disp!='disproven','A reviewed improvement cannot be recorded as disproven without a revised finding')
        return F._register(root,s,'elevation_resolution',F._dir(root,'progressive/elevation/records')/(f'resolve_{s["generation"]+1}.json'),record,finding=r['finding'],candidate=after['id'])

def proof(root,s):
    e=N.last_event(s,'elevation_critique');K.need(e is not None,'Independent source audit and seven critic perspectives required');record=_read(root,e);r=record['review'];c,ce,primary=_current(root,s,r['candidate']);K.need(record['candidate_sha256']==ce['sha256'],'Critique candidate changed');K.need(validate_critique(r,c,primary['reviewer'])==record['scores'],'Quality assessment changed');K.need(all(x['score']>=x['floor'] for b in record['scores'].values() for x in b.values()),'Quality floor not achieved');f,closed=_frontier(root,s);
    if 'art_direction' in c['design']:
        from . import art_direction as A
        A.assess(r['art_direction'],c['design']['art_direction'])
    K.need(set(f)==set(closed),'Unresolved refinement frontier: '+', '.join(sorted(set(f)-set(closed))));
    for fid,x in closed.items():
        K.need(x['candidate']==c['id'] and x['candidate_sha256']==ce['sha256'],'Finding needs revalidation against current candidate: '+fid)
        prior,pe=candidate(root,s,f[fid]['candidate']);K.need(x['baseline_sha256']==pe['sha256'],'Comparative baseline changed')
        if 'experiment_sha256' in x:
            test,te=candidate(root,s,x.get('experiment',x['candidate']));K.need(x['experiment_sha256']==te['sha256'],'Comparative experiment changed');scope=x.get('experiment_scope',{});finding=f[fid]['finding'];K.need(scope.get('axis')==finding['axis'] and scope.get('interval')==finding['interval'] and scope.get('before')!=scope.get('after') and bool(scope.get('changed_inputs')),'Missing current interval-bound experiment evidence: '+fid)
    for fid,x in closed.items():
        if 'attempt_sha256' in x:K.need(any(a['record_sha256']==x['attempt_sha256'] and a['outcome']=='improved' and a['experiment']==x.get('experiment',x['candidate']) for a in attempts(root,s,fid)),'Registered improvement attempt changed')
    return {'candidate':c['id'],'candidate_sha256':ce['sha256'],'critique_sha256':e['sha256'],'frontier_sha256':K.canonical({'findings':f,'resolutions':closed}),'resource_limited':[k for k,v in closed.items() if v['disposition']=='resource_limited'],'scope':'authored comparative quality and coverage review; not proof of absolute artistic optimality'}

def status(root):
    s,g=K.load(root);f,c=_frontier(root,s);return {'candidates':[e['candidate'] for e in events(s,'elevation_candidate')],'findings':{k:{**v,'resolution':c.get(k),'owner_pass':CAUSES[v['finding']['cause']]} for k,v in f.items()},'pending_attempt_reviews':pending_attempts(root,s),'attempts':attempts(root,s),'ready_frontier':sorted((k for k in f if k not in c),key=lambda k:(f[k]['finding']['kind']=='opportunity',('critical','major','minor','optional').index(f[k]['finding']['severity']),k))}

def template(root,cid):
    from . import progressive as F
    s,g=K.load(root);c,_,_= _current(root,s,cid);d=c['design'];return {**({'art_direction':{k:{'status':'pending','observation':''} for k in d['art_direction']}} if 'art_direction' in d else {}),'candidate':cid,'reviewer':'','source_audit':{'method':'','sources':{x['id']:'' for x in F.policy(s)['source']['sources']},'beats':[{'index':b['index'],'observation':'','requirements':b['requirements'],'gaps':[]} for b in d['beats']]},'beats':[{'index':b['index'],'heat':0,'heat_reason':'','axes':{a:{'critic':k,'score':0,'frames':F._frames(b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1]),'observation':'','opportunity_scan':'','findings':[]} for k,v in CRITICS.items() for a in v}} for b in d['beats']],'findings':[],'restraint':'','playback':'','audio_review':'pending'}


def restore(root,cid,generation):
    """Restore the exact archived candidate only when its contract and dependencies still match.
    Never roll back a newly discovered requirement or adopt a different registry revision.
    """
    from . import progressive as F
    from . import progressive_design as D
    root=Path(root)
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);c,e=candidate(root,s,cid);p=F.policy(s);K.need(c['contract_sha256']==s['contract_sha256'] and c['source_sha256']==K.canonical(p['source']),'Cannot roll back a changed production contract');D.current_source(root,p,native=True);base=K.safe_file(root,e['path']).parent
        K.need(not (root/'release.json').exists(),'Released production is immutable; prepare a revised production')
        # Only restore controller-captured paths. Reject links in every component.
        mapping=c['restore_files'];absent=c['absent_files'];K.need(set(absent)<= {'cinematic.json','production_review.json'},'Invalid absent path');backup={};created=[];existing=set(mapping)|set(absent);reviewdir=root/'creative_review/preview'
        if reviewdir.is_dir():
            for f in reviewdir.rglob('*'):
                K.need(not f.is_symlink(),'Linked review path refused')
                if f.is_file():existing.add(f.relative_to(root).as_posix())
        with tempfile.TemporaryDirectory(prefix='.restore-',dir=root) as tmp:
            tmp=Path(tmp)
            try:
                for name in sorted(existing):
                    K.relative(name);q=root
                    for part in Path(name).parts:q=q/part;K.need(not q.is_symlink(),'Linked restore destination refused')
                    if q.exists():K.need(q.is_file(),'Restore destination is not a file');b=tmp/'before'/name;b.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(q,b);backup[name]=b
                    else:created.append(name)
                for name in sorted(existing-set(mapping)):(root/name).unlink(missing_ok=True)
                for name,source in mapping.items():
                    src=K.safe_file(base,source);q=root/name;q.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,q);K.need(digest(q)==c['files'][source],'Restored bytes mismatch')
                K.need(N.preview_fingerprint(root,s)==c['fingerprint'],'Restored inputs or registry dependencies no longer reproduce candidate')
                for kind,fields in c['events'].items():K._event(s,kind,**fields)
                F._direction(root,s);N.verify_rehearsal(root,s,full=True);F._native_review(root,s)
                K._event(s,'elevation_restored',candidate=cid,candidate_sha256=e['sha256']);K._save(root,s)
            except BaseException:
                for name in created:(root/name).unlink(missing_ok=True)
                for name,b in backup.items():(root/name).parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(b,root/name)
                raise
    return {'candidate':cid,'generation':s['generation'],'restored':True,'advance_required':True}
