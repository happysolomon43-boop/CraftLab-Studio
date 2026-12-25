"""Native plan reconciliation, rehearsal, bounded publication and preview evidence.
Uses existing creative compiler, scene builder, registry and renderer. No final approval.
"""
from pathlib import Path
import copy, math, shutil, tempfile, subprocess
from . import kernel as K, progressive_design as D, progressive_previs as P
from reference_engine.common import ROOT, digest, write, identifier


def policy(s):return s['contract']['progressive']
def subject_map(s):return K.rows(policy(s)['design']['subjects'],'subjects')
def signature(root,p):
    from . import workflow
    from reference_engine.render import signature as ref_signature
    return ref_signature(root) if p['source']['mode']=='reference' else workflow.script_signature(root)

def last_event(s,name,**matches):
    return next((e for e in reversed(s['history']) if e['event']==name and all(e.get(k)==v for k,v in matches.items())),None)


def adoption(root,s,sid):
    from director_engine.creative.requirements import revision
    sub=subject_map(s)[sid]
    if sub['route']=='reuse':
        if sub['kind']=='effect':return {'asset':sub['asset'],'revision':sub['revision'],'route':'reuse'}
        actual=revision(sub['kind'],sub['asset']);K.need(actual['revision']==sub['revision'],'Reused asset revision changed: '+sid)
        direction=actual.get('fabrication_art_direction_sha256')
        if direction:
            from fabrication_engine.publication import token
            K.need(direction==token(policy(s)['design'].get('art_direction')),'Fabricated carrier belongs to a different protected artistic direction: '+sid)
        return {'asset':sub['asset'],'revision':sub['revision'],'route':'reuse','dependency':actual}
    event=last_event(s,'progressive_asset_published',subject=sid);K.need(event is not None,'No registered publication for constructed subject '+sid)
    from . import craftsmanship as C
    from visual_asset_engine.construction import service
    from visual_asset_engine.construction import publication as Pub
    kind=Pub.kind_for(sub);K.need(event.get('native_kind')==kind,'Publication representation does not match constructed subject')
    current=C.current_plan(root,sid);K.need(K.canonical(current)==event['plan_sha256'],'Published subject construction plan changed')
    v=service.verify(root,sid,event['run']);K.need(v['current'] and v['status']=='construction_candidate' and v['manifest_sha256']==event['manifest_sha256'],'Adopted native construction candidate is stale')
    c=K.read(K.safe_file(root,C.plan_path(sid,5)));K.need(c['run']==event['run'] and c['manifest_sha256']==event['manifest_sha256'],'Published asset is not the current M5 candidate')
    directory,m,receipt=Pub.native_metadata(kind,event['asset']);actual=revision(kind,event['asset']);K.need(actual['revision']==event['revision'],'Published registry revision changed')
    lineage=K.read(directory/'lineage.json');K.need(K.canonical(lineage)==event['lineage_sha256'] and lineage['construction_manifest_sha256']==v['manifest_sha256'] and lineage['source_sha256']==digest(service.candidate_path(root,sid,event['run'])/'model.blend'),'Publication lineage mismatch')
    return {'asset':event['asset'],'revision':actual['revision'],'kind':kind,'route':'construct','dependency':actual,'candidate':event['run'],'manifest_sha256':v['manifest_sha256']}


def bindings(root,s):
    p=policy(s)
    if 'carrier_contracts' in p['design']:
        from fabrication_engine.production import verify_design
        K.need(verify_design(p['design'],p['source']['clock'],strict=True)==p['design']['carrier_contracts'],'Carrier contract no longer matches registry')
    subs=subject_map(s);adopted={sid:adoption(root,s,sid) for sid in subs};result=[]
    for x in p['design']['instances']:
        sub=subs[x['subject']];ad=adopted[x['subject']];a,z=x['interval'];r={'id':x['id'],'description':sub['description'],'status':'resolved','asset_kind':ad.get('kind',sub['kind']),'asset_id':ad['asset'],'instance':x['instance'],'start_frame':a,'end_frame':z,'revision':ad['revision'],'capabilities':x['capabilities']}
        if 'content' in x:r['content']=copy.deepcopy(x['content'])
        if 'dependency' in ad:K.need(set(x['capabilities'])<=set(ad['dependency']['capabilities']),'Required native capability unavailable: '+x['id'])
        result.append(r)
    return result


def declared_coverage(plan,clock):
    """Enumerate explicitly authored native occurrences (not incidental set-generated detail)."""
    result=[];fps=clock['fps']
    for i,(b,seg) in enumerate(zip(plan['beats'],clock['segments'])):
        a,z=seg['start_frame'],seg['end_frame'];K.need(not any(b.get(k) for k in ('turkeys','boxes','frames','signs','bus')),'Explicit creature or special geometry needs a typed publication/binding adapter')
        K.need(not b.get('physics',{}).get('assets'),'Explicit physics asset placements need a typed publication/binding adapter')
        def add(k,name,asset,lo=a,hi=z):
            K.need(lo<hi,'Empty native occurrence');result.append({'beat':i,'kind':k,'instance':name,'asset_id':asset,'interval':[lo,hi]})
        add('set',b['set'],b['set'])
        for role in b.get('place',{}):
            if role in b.get('articulated',{}):
                q=b['articulated'][role];K.need('starter' not in q and q.get('asset'),'Starter rig needs its own verified feature-binding adapter');add('articulated_rig',role,q['asset']);continue
            asset=b.get('outfit_assets',{}).get(role,plan['cast'].get(role))
            if role in b.get('wardrobe',{}):asset=plan.get('characters',{}).get(role,{}).get('wardrobe',{}).get(b['wardrobe'][role])
            K.need(isinstance(asset,str),'Native actor lacks asset identity');add('character',role,asset)
        for q in b.get('props',[]):
            K.need(isinstance(q.get('name'),str) and isinstance(q.get('prop'),str),'Native prop lacks stable instance or asset identity')
            lo=max(a,a+math.ceil(q.get('show',0)*fps-1e-8));hi=min(z,a+math.ceil(q.get('hide',(z-a)/fps)*fps-1e-8));
            if lo<hi:add('prop',q['name'],q['prop'],lo,hi)
        for e in b.get('physics',{}).get('effects',[]):
            if e.get('kind')=='raincloud':
                q=e['raincloud'];lo=max(a,q['start_frame']);hi=min(z,q['end_frame']);
                if lo<hi:add('effect',q['id'],'raincloud',lo,hi)
            else:K.need(False,'Explicit effect requires an exact supported effect binding: '+str(e.get('kind')))
    return result


def check_plan(root,s,plan,clock,rows):
    expected=bindings(root,s);K.need(rows==expected,'Native score requirements must equal the generated exact feature bindings')
    from director_engine.creative.requirements import bind
    bound=bind(expected,plan,clock);K.need(bound==plan.get('requirement_bindings',[]),'Native requirement binding differs from generated rows')
    for o in declared_coverage(plan,clock):
        k=(o['kind'],o['instance'],o['asset_id']);ranges=[[r['start_frame'],r['end_frame']] for r in expected if (r['asset_kind'],r['instance'],r['asset_id'])==k]
        K.need(D.covers(ranges,*o['interval']),'Unenrolled native occurrence: '+str(o))
    return bound


def current_plan(root,s):
    from director_engine.creative import atelier
    p=policy(s);D.current_source(root,p);doc=atelier.verify(root,p['source']['clock']);K.need(doc is not None,'Compile native creative direction after adoption');plan=K.read(K.safe_file(root,p['source']['plan']));bound=check_plan(root,s,plan,doc['clock'],doc['score']['requirements']);return doc,plan,bound


def constructed_ready(root,s,g):
    v=K._view(root,s,g)
    K.need(v['gates']['understand'] and v['gates']['previsualize'] and v['gates']['engineer'],'Understanding, previsualization and engineering gates must pass first')
    for sid,sub in subject_map(s).items():
        if sub['route']=='construct':K.need(v['subject_maturity'][sid]>=5,'Constructed subject has not passed intrinsic craftsmanship: '+sid)
        else:K.need(v['subject_maturity'][sid]>=0,'Reused subject is not engineered: '+sid)
    return v


def apply(root,score,revise=None):
    from director_engine.creative import atelier
    root=Path(root);s,g=K.load(root);constructed_ready(root,s,g);p=policy(s);D.current_source(root,p,native=True);expected=bindings(root,s);score=copy.deepcopy(score)
    K.need(score.get('requirements') in ([],expected),'Score contains different feature requirements; reconcile the design rather than silently replacing them');score['requirements']=expected
    def precommit(plan,report):
        now,graph=K.load(root);K.need(now['generation']==s['generation'] and now['contract_sha256']==s['contract_sha256'],'Production changed during creative compilation');check_plan(root,now,plan,report['clock'],report['score']['requirements'])
    return atelier.apply(root,score=score,clock=p['source']['clock'],revise=revise,_precommit=precommit)


def scene_bakes(root,doc,plan):
    """Use the real native builder, not a JSON plan masquerading as evaluation."""
    from reference_engine.runtime import town,load_clip
    m=town();fps=doc['clock']['fps']
    if doc['mode']=='reference':_,_,_,build=load_clip(root,plan)
    else:
        q=m.Plan.__new__(m.Plan);q.clip=str(root);q.p=copy.deepcopy(plan);q.tm=K.read(Path(root)/'timings.json');q.fps=fps;q._time_beats();build=lambda i:m.build_beat(q,i)
    for i,seg in enumerate(doc['clock']['segments']):
        scene=build(i);data=scene.bake(fps);K.need(len(data['frames'])==seg['end_frame']-seg['start_frame'] and data['fps']==fps,'Native rehearsal changed clock')
        expected=[round(sh['at']*fps) for sh in plan['beats'][i]['shots']];actual=[j for j,f in enumerate(data['frames']) if j==0 or f['cut']!=data['frames'][j-1]['cut']];K.need(actual==expected,'Native rehearsal changed cut timing')
        required=[r for r in plan['requirement_bindings'] if any(x['beat']==i for x in r['spans'])];actual_ids=[r['id'] for r in data.get('requirement_bindings',[])];K.need(actual_ids==[r['id'] for r in required],'Native rehearsal lost required binding')
        issues=list(data.get('motion_report',{}).get('issues',[]))+list(data.get('physics_report',{}).get('issues',[]));collisions=scene.collisions();K.need(not issues and not collisions,'Native rehearsal has unresolved motion, physics or collision findings: '+str(issues+list(collisions)))
        from fabrication_engine.production import verify_bake_contract
        verify_bake_contract(data,first=seg['start_frame'])
        yield seg,data

def root_position(data,kind,name,frame):
    if kind in ('character','articulated_rig'):
        a=data['frames'][frame]['actors'].get(name);K.need(a and a['vis'],'Required actor is not visible in rehearsal');return list(a['loc']),None
    K.need(kind=='prop','Unsupported native position interface');ps=[x for x in data['props'] if x.get('name')==name];K.need(len(ps)==1,'Native prop root not uniquely found');q=ps[0]
    K.need(not q.get('path') and not q.get('attach') and not q.get('attachment') and not any(name in str(v) for v in data.get('held',{}).values()),'Moving/attached prop root needs evaluated native interface adapter');K.need(not q.get('components'),'Articulated prop clearance needs evaluated geometry');pos=list(q['pos']);size=list(q['size']);K.need(len(pos)==3 and len(size)==3,'Native position or dimensions unavailable')
    if abs(q.get('yaw',0))>1e-8:size=None
    return pos,size


def evaluate_interfaces(p,bakes):
    instances=K.rows(p['design']['instances'],'instances');subjects=K.rows(p['design']['subjects'],'subjects');res={}
    from physics_engine.native_relations import rehearsed,KINDS
    mesh={}
    for seg,b in bakes:
        for r in rehearsed(b):mesh.setdefault(r['id'],[]).append(r)
    for it in p['design']['interfaces']:
        if it['kind'] in KINDS:
            rows=mesh.get(it['id'],[]);K.need(sum(x['samples'] for x in rows)==it['interval'][1]-it['interval'][0],'Incomplete native mesh interface rehearsal');res[it['id']]={'kind':it['kind'],'interval':it['interval'],'minimum':min(x['minimum'] for x in rows),'maximum':max(x['maximum'] for x in rows),'samples':sum(x['samples'] for x in rows),'scope':'registered native evaluated surfaces transformed by CPU scene bake; actual Blender world verification required'};continue
        vals=[]
        for seg,b in bakes:
            lo=max(seg['start_frame'],it['interval'][0]);hi=min(seg['end_frame'],it['interval'][1]);
            for f in range(lo,hi):
                positions=[]
                for k in ('a','b'):
                    x=instances[it[k]];kind=subjects[x['subject']]['kind'];positions.append(root_position(b,kind,x['instance'],f-seg['start_frame']))
                (a,aa),(c,cc)=positions
                if it['kind']=='root_distance':v=math.dist(a,c)
                else:
                    K.need(aa is not None and cc is not None,'Actual clearance currently supports only static axis-aligned native prop envelopes')
                    v=P.aabb_distance([[a[0]-aa[0]/2,a[1]-aa[1]/2,a[2]],[a[0]+aa[0]/2,a[1]+aa[1]/2,a[2]+aa[2]]],[[c[0]-cc[0]/2,c[1]-cc[1]/2,c[2]],[c[0]+cc[0]/2,c[1]+cc[1]/2,c[2]+cc[2]]])
                vals.append(v)
        K.need(len(vals)==it['interval'][1]-it['interval'][0],'Incomplete native interaction interval');lo,hi=min(vals),max(vals);K.need(lo+1e-8>=it['minimum'] and hi-1e-8<=it['maximum'],'Native interface outside engineering tolerance: '+it['id']);res[it['id']]={'kind':it['kind'],'interval':it['interval'],'minimum':lo,'maximum':hi,'samples':len(vals),'scope':'native baked roots or static axis-aligned prop envelope, not hand contact or mesh collision certification'}
    return res


def rehearse(root,s,out):
    p=policy(s);D.current_source(root,p,native=True);doc,plan,bound=current_plan(root,s);sig=signature(root,p);bakes=list(scene_bakes(root,doc,plan));rows=[]
    for i,(seg,b) in enumerate(bakes):
        name=f'beat_{i:04d}.json';write(out/name,b);rows.append({'beat':i,'interval':[seg['start_frame'],seg['end_frame']],'file':name,'sha256':digest(out/name),'bindings':[r['id'] for r in b.get('requirement_bindings',[])],'frames':len(b['frames'])})
    interfaces=evaluate_interfaces(p,bakes);K.need(sig==signature(root,p),'Native plan/assets changed during rehearsal');D.current_source(root,p,native=True);r={'schema':'studio-progressive-rehearsal/v1','signature':sig,'plan_sha256':digest(root/p['source']['plan']),'direction_sha256':digest(root/'creative_direction.json'),'design_sha256':K.canonical(p['design']),'bindings_sha256':K.canonical(bound),'beats':rows,'interfaces':interfaces,'scope':'actual CPU native scene bake; Blender evaluation and artistic review not inferred'};write(out/'report.json',r);return r


def verify_rehearsal(root,s,*,full=False):
    p=policy(s);e=last_event(s,'progressive_rehearsal');K.need(e is not None,'No controller-registered native rehearsal');out=K.safe_file(root,e['path']+'/report.json').parent;r=K.read(out/'report.json');K.need(digest(out/'report.json')==e['report_sha256'],'Rehearsal report changed');doc,plan,bound=current_plan(root,s);K.need(r['signature']==signature(root,p) and r['plan_sha256']==digest(Path(root)/p['source']['plan']) and r['direction_sha256']==digest(Path(root)/'creative_direction.json') and r['design_sha256']==K.canonical(p['design']) and r['bindings_sha256']==K.canonical(bound),'Native rehearsal stale');K.need(len(r['beats'])==len(p['source']['beats']),'Missing rehearsal beats');bakes=[]
    for i,(b,seg) in enumerate(zip(r['beats'],p['source']['clock']['segments'])):
        K.need(b['beat']==i and b['interval']==[seg['start_frame'],seg['end_frame']] and b['frames']==seg['end_frame']-seg['start_frame'] and digest(K.safe_file(out,b['file']))==b['sha256'],'Native rehearsal artifact changed');
        if full:bakes.append((seg,K.read(out/b['file'])))
    if full:K.need(evaluate_interfaces(p,bakes)==r['interfaces'],'Native engineering evidence changed')
    return r,e


def preview_manifest(root,p):return 'preview_manifest.json' if p['source']['mode']=='reference' else 'script_preview_manifest.json'

def render_fingerprint(root,s,quality):
    """Verify native renderer evidence and exact media; does not decode repeatedly."""
    from director_engine.creative.render_evidence import manifest_digest
    p=policy(s);doc,plan,bound=current_plan(root,s);K.need(quality in ('preview','final'),'Invalid render quality');name=preview_manifest(root,p) if quality=='preview' else ('final_manifest.json' if p['source']['mode']=='reference' else 'script_final_manifest.json');m=K.read(K.safe_file(root,name));video=K.safe_file(root,'preview.mp4' if quality=='preview' else 'out.mp4');K.need(m['signature']==signature(root,p) and m['output_sha256']==digest(video),'Native render is stale');receipts=manifest_digest(plan,m);K.need(receipts is not None,'Missing required feature render receipts')
    reports=m['cinematic_reports'];observed={}
    from physics_engine.native_relations import beat_specs,verify_render as verify_relations
    for i,(seg,report) in enumerate(zip(doc['clock']['segments'],reports)):
        b=[r for r in bound if any(x['beat']==i for x in r['spans'])];verify_relations({'mesh_interfaces':beat_specs(root,b,seg['start_frame'],seg['end_frame'])},report)
    for r in bound:
        data=[o for report in reports for o in report.get('required_camera_observations',[]) if o['id']==r['id']]
        K.need(data and all(o['mesh_count']>0 and o['sampled_vertices']>0 and o['bounds'] is not None for o in data),'Required native geometry not observed: '+r['id']);K.need(r['kind']=='set' or any(o['projected_inside']>0 for o in data),'Required feature is outside every sampled camera: '+r['id']);observed[r['id']]=data
    result={'signature':m['signature'],'manifest_sha256':digest(Path(root)/name),'video_sha256':digest(video),'feature_receipt_sha256':receipts,'observations_sha256':K.canonical(observed)}
    if 'carrier_contracts' in p['design']:
        from fabrication_engine.production import replay
        carrier=replay(root,s,doc,plan,reports)
        if carrier is not None:result['carrier_receipt_sha256']=carrier
    return result


def preview_fingerprint(root,s):return render_fingerprint(root,s,'preview')

def verify_preview(root,s):
    e=last_event(s,'progressive_preview');K.need(e is not None,'No controller-registered native preview');p=policy(s);r=K.read(K.safe_file(root,e['report']));K.need(digest(Path(root)/e['report'])==e['report_sha256'],'Native preview registration changed');K.need(r['fingerprint']==preview_fingerprint(root,s),'Registered native preview changed');K.need(r['audit']['frames']==p['source']['clock']['total_frames'] and r['audit']['fps']==str(p['source']['clock']['fps']),'Preview clock changed');
    for k,v in r['samples'].items():K.need(digest(K.safe_file(root,v['file']))==v['sha256'],'Native review frame changed: '+k)
    return r,e


def capture_required_samples(root,s,out,*,quality='preview'):
    import cv2
    from PIL import Image
    from . import surface_studies as T13
    p=policy(s);wanted=T13.frames(p['design'])
    for b in p['design']['beats']:
        a,z=b['shots'][0]['interval'][0],b['shots'][-1]['interval'][1];wanted.add((a+z-1)//2)
    for r in [*p['design']['requirements'],*p['design']['instances']]:
        a,z=r['interval'];wanted|={a,(a+z-1)//2,z-1}
    K.need(len(wanted)<=3000,'Native evidence sample budget exceeded');out.mkdir();cap=cv2.VideoCapture(str(Path(root)/('preview.mp4' if quality=='preview' else 'out.mp4')));K.need(cap.isOpened(),'Cannot open native render');rows={}
    try:
        for i in range(max(wanted)+1):
            ok,frame=cap.read();K.need(ok,'Native preview cannot decode frame '+str(i));
            if i in wanted:
                name=f'frame_{i:07d}.png';im=Image.fromarray(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB));im.save(out/name);rows[str(i)]={'file':(out/name).relative_to(root).as_posix(),'sha256':digest(out/name),'size':list(im.size)}
    finally:cap.release()
    return rows


def publish(root,subject,asset,rights,generation,timeout=1800):
    """Publish a verified editable native subject. No lossy fallback or release authority."""
    from . import craftsmanship as C
    from visual_asset_engine.construction import service,publication as Pub
    from director_engine.creative.requirements import revision
    from bounce.core.propinfo import PROPS
    root=Path(root);identifier(asset);K.need('_v' in asset and asset.rsplit('_v',1)[1].isdigit() and int(asset.rsplit('_v',1)[1])>0,'Publication needs immutable versioned asset ID');K.fields(rights,('license','source','author'),('head','set'));[K.text(rights[k],'publication rights') for k in ('license','source','author')]
    with K.locked(root):
        s,g=K.load(root);K._generation(s,generation);sub=subject_map(s)[subject];K.need(sub['route']=='construct','Only constructed subjects can be published');kind=Pub.kind_for(sub);K.need(K._view(root,s,g)['subject_maturity'][subject]>=5,'Intrinsic craftsmanship must pass before publication');plan=C.current_plan(root,subject);e=K.read(K.safe_file(root,C.plan_path(subject,5)));v=service.verify(root,subject,e['run']);K.need(v['status']=='construction_candidate' and v['current'] and v['manifest_sha256']==e['manifest_sha256'],'No current accepted construction candidate');candidate=service.candidate_path(root,subject,e['run']);m=K.read(candidate/'manifest.json');K.need(m['stage']=='final','Publication requires final native candidate');coord=m['coordinates_to_studs'];clock=m['clock'];K.need(asset not in PROPS and not Pub.registry_dir(kind,asset).exists(),'Asset revision already exists or conflicts with native prop')
        K.need(('head' in rights)==(kind=='articulated_rig') and ('set' in rights)==(kind=='set'),'Native actor requires head landmark; native set requires stage metadata')
        if kind=='articulated_rig':
            h=K.fields(rights['head'],('component','bone','point'));identifier(h['component']);K.text(h['bone'],'head bone');K.need(h['point'] in ('head','tail'),'Invalid head landmark')
        if kind=='set':Pub.validate_set_metadata(rights['set'],asset)
        with tempfile.TemporaryDirectory(prefix='.native-publication-',dir=root) as tmp:
            work=Path(tmp);job={'operation':'publication','source':str(candidate/'model.blend'),'snapshot':str(candidate/'inputs'),'expected':str(candidate/'native_receipt.json'),'reopened':str(candidate/'reopened.json'),'output':str(work),'kind':kind,'coordinates':coord,'clock':clock,'head':rights.get('head')};runtime=service.native_worker(work,job,timeout)
            receipt=K.read(K.safe_file(work,'native_receipt.json'));Pub.verify_receipt(receipt,K.read(K.safe_file(work,'surfaces.json')),digest(K.safe_file(work,'model.blend')));K.need(receipt['source_sha256']==digest(candidate/'model.blend') and receipt['kind']==kind and receipt['coordinates']==coord and receipt['timing']==Pub.clock_info(clock,receipt['timing']['animated']),'Native publication receipt differs from source contract');K.need(service.verify(root,subject,e['run'])['manifest_sha256']==v['manifest_sha256'],'Construction candidate changed during publication')
            lineage={'schema':Pub.SCHEMA,'subject':subject,'construction_manifest_sha256':v['manifest_sha256'],'source_sha256':receipt['source_sha256'],'runtime':runtime,'coordinates':coord,'clock':clock,'inputs_sha256':Pub.archive_inputs(candidate,work/'source_inputs.zip')};write(work/'lineage.json',lineage)
            directory,manifest=Pub.register(work,asset,kind,rights)
            try:
                if kind=='set':Pub.register_set(work,asset,rights['set'],digest(directory/'manifest.json'))
                rev=revision(kind,asset);K._event(s,'progressive_asset_published',subject=subject,asset=asset,native_kind=kind,revision=rev['revision'],run=e['run'],manifest_sha256=v['manifest_sha256'],plan_sha256=K.canonical(plan),lineage_sha256=K.canonical(lineage));K._save(root,s)
            except BaseException:
                # Registry revisions are not adopted without a matching kernel event.
                # Preserve a published revision for investigation if the kernel commit fails.
                raise
    return {'asset':asset,'kind':kind,'revision':rev['revision'],'production_accepted':False}
