"""Production-facing carrier capabilities, schedules and replayable native evidence."""
from .contracts import require

ADVANCED_TAGS={
    'streams':'streamed_surface',
    'mechanisms':'canonical_mechanism',
    'interaction_contract':'surface_control',
}
def tags(e):
    return [tag for field,tag in ADVANCED_TAGS.items() if e.get(field)]

def evidence(asset):
    from physics_engine import assets
    from reference_engine.common import read
    if not (assets.LIB/asset).is_dir():return None
    d,m=assets.get(asset)
    if 'fabrication_evidence.json' not in m['files']:return None
    return read(d/'fabrication_evidence.json')

def verify_design(design,clock,*,strict=False):
    """Inspect pinned reused carriers without creating, editing or approving assets."""
    subs={s['id']:s for s in design['subjects']};studies=design.get('surface_studies',{});rows={}
    for i in design['instances']:
        sub=subs[i['subject']]
        if sub['kind']!='prop' or sub['route']!='reuse':continue
        e=evidence(sub['asset'])
        if not e:continue
        required=tags(e)
        if not required:continue
        from physics_engine import assets
        from reference_engine.common import digest
        directory,_=assets.get(sub['asset'])
        require(digest(directory/'manifest.json')==sub['revision'],'Pinned carrier revision changed: '+i['id'])
        programs=e.get('functional_tracks',{})
        require(all(p['frames']==clock['total_frames'] and p['fps']==clock['fps'] for p in programs.values()),'Carrier canonical clock differs: '+i['id'])
        a,z=i['interval']
        if strict or design.get('carrier_contracts'):
            require(set(required)<=set(i['capabilities']),'Advanced carrier capabilities must be explicitly bound: '+i['id'])
            surfaces={s for s in programs}
            asserted={s.get('surface') for s in i.get('content',[])}
            require(surfaces<=asserted,'Each programmed surface needs exact content assertions: '+i['id'])
            from .content import inspect_surface
            tracks={name:row['keys'] for name,row in programs.items()}
            for assertion in i.get('content',[]):
                if assertion.get('surface') in surfaces:
                    inspect_surface(sub['asset'],assertion,tracks,a,z)
            if 'surface_studies' in design.get('required_checks', ()):
                for surface in surfaces:
                    ranges=[]
                    for study in studies.values():
                        if study['instance']==i['id'] and study['surface']==surface:
                            f=study['frames'];ranges.append((f[0],f[-1]+1))
                    end=a
                    for lo,hi in sorted(ranges):
                        if lo<=end:end=max(end,hi)
                    require(end>=z,'Required surface_studies check must cover the programmed surface window: '+i['id']+'/'+surface)
            if e.get('interaction_contract'):
                events=[r for r in e['interaction_contract']['events'] if a<=r['frame']<z]
                actors={r['actor'] for r in events}
                for actor in actors:
                    matches=[x for x in design['instances'] if x['instance']==actor and subs[x['subject']]['kind'] in ('character','articulated_rig')]
                    require(matches,'Carrier interaction actor is not enrolled: '+actor)
                for event in events:
                    require(any(x['instance']==event['actor'] and x['interval'][0]<=event['frame']<x['interval'][1] for x in design['instances']),'Actor contact outside enrolled interval')
                    req={r['id'] for r in design['requirements'] if r['kind']=='interaction' and r['interval'][0]<=event['frame']<r['interval'][1]}
                    actor_ids={x['id'] for x in design['instances'] if x['instance']==event['actor'] and x['interval'][0]<=event['frame']<x['interval'][1]}
                    require(any(r['requirement'] in req and r['interval'][0]<=event['frame']<r['interval'][1] and
                                ((r['a']==i['id'] and r['b'] in actor_ids) or (r['b']==i['id'] and r['a'] in actor_ids))
                                for r in design['interfaces']),'Carrier contact lacks an exact enrolled actor/carrier interface')
        rows[i['id']]={'asset':sub['asset'],'revision':sub['revision'],'capabilities':required,'programs':programs,'content_sha256':e['content_sha256']}
    return rows

def verify_bake_contract(bake,*,first=None):
    from .displays import validate_baked
    length=len(bake['frames'])
    for prop in bake.get('props',[]):
        if prop.get('kind')!='premium' or not prop.get('asset'):continue
        e=evidence(prop['asset'])
        if not e or not tags(e):continue
        require('display_timeline' in prop,'Advanced carrier lost its canonical timeline')
        validate_baked(prop,length)
        timeline=prop['display_timeline'];start=timeline['first_frame']
        if first is not None:require(start==first,'Carrier timeline begins at wrong canonical beat')
        require(all(row['fps']==bake['fps'] for row in e['functional_tracks'].values()),'Carrier bake frame rate differs')
        for event in (e.get('interaction_contract') or {}).get('events',[]):
            f=event['frame']-start
            if not 0<=f<length:continue
            if 'contact_anchors' in bake:
                matches=[a for a in bake['contact_anchors'] if isinstance(a,dict) and a.get('anchor_id')==event['contact'] and a.get('frame')==f]
                require(len(matches)==1,'Carrier event lacks a world-space contact_anchors sample')
                continue
            from .interaction import _adapter_contact_key
            adapter_key=_adapter_contact_key()
            payload=bake.get(adapter_key,{}) if adapter_key else {}
            role=payload.get('actors',{}).get(event['actor'],{})
            matches=[c for c in role.get('contacts',[]) if c['id']==event['contact']]
            require(len(matches)==1,'Carrier event lacks its authored contact track')
            samples=[v for v in matches[0]['samples'] if v['frame']==f and abs(v['weight']-1)<1e-6]
            require(len(samples)==1,'Carrier event lacks a full-weight canonical contact sample')

def verify_bake(bake,report):
    from .displays import verify_render as displays
    from .interaction import verify_render as interactions
    from .mechanisms import verify_render as mechanisms
    verify_bake_contract(bake)
    displays(bake,report);interactions(bake,report);mechanisms(bake,report)

def requires_replay(plan):
    return any((e:=evidence(p['prop'])) and tags(e) for b in plan['beats'] for p in b.get('props',[]) if 'prop' in p)

def replay(root,s,doc,plan,reports):
    """Recheck full actual native receipts, using the normal scene baker."""
    if not requires_replay(plan):return None
    from production_engine import kernel as K
    from reference_engine.common import digest
    from .publication import token
    require(len(reports)==len(doc['clock']['segments']),'Carrier receipt beat count differs')
    event=next((e for e in reversed(s.get('history',[])) if e.get('event')=='progressive_rehearsal'),None)
    require(event is not None,'No controller-registered native rehearsal')
    report_path=K.safe_file(root,event['path']+'/report.json')
    require(digest(report_path)==event['report_sha256'],'Rehearsal report changed')
    registered=K.read(report_path)
    folder=report_path.parent
    require(len(registered.get('beats',[]))==len(doc['clock']['segments']),'Missing rehearsal beats')
    result=[]
    for i,(seg,row,report) in enumerate(zip(doc['clock']['segments'],registered['beats'],reports)):
        bake_path=K.safe_file(folder,row['file'])
        require(row.get('beat')==i and row.get('interval')==[seg['start_frame'],seg['end_frame']] and row.get('frames')==seg['end_frame']-seg['start_frame'] and digest(bake_path)==row.get('sha256'),'Native rehearsal artifact changed')
        bake=K.read(bake_path)
        length=len(bake['frames'])
        require(report.get('still_frames') is None and report.get('rendered_frame_range')==[0,length],'Carrier production proof requires complete native frame range')
        verify_bake_contract(bake,first=seg['start_frame']);verify_bake(bake,report)
        from .interaction import _adapter_contact_key
        adapter_key=_adapter_contact_key()
        keys=('fabricated_display_states','fabricated_interactions','fabricated_mechanisms','contact_anchors') + ((adapter_key,) if adapter_key else ())
        result.append({'start_frame':seg['start_frame'],'end_frame':seg['end_frame'],'receipt_sha256':token({k:report.get(k) for k in keys if k in report or k!='contact_anchors'})})
    return token(result)
