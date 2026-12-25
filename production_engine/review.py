"""Explicit shot-level evidence ledger. A declaration is never automatic proof of visual quality."""
from pathlib import Path
from reference_engine.common import read,write,digest
FIELDS=('characters','wardrobe','environment','action','camera','lighting','audio')


def template(d):
    d=Path(d);m=read(d/'reference.json');e=d/'production_evidence/evidence.json'
    if not e.is_file(): raise ValueError('Build production evidence first')
    evidence=read(e)
    if evidence['reference_sha256']!=digest(d/'reference.json'): raise ValueError('Evidence stale')
    doc={'schema':'production-review/v1','reference_sha256':digest(d/'reference.json'),'evidence_sha256':digest(e),'plan_sha256':digest(d/'reference_plan.json'),
         'reviewer':'','candidate_cuts':[{'source_frame':c['source_frame'],'decision':'pending','notes':''} for c in evidence['candidate_cuts']],
         'shots':[{'shot_id':s['id'],'observations':{k:{'description':'','confidence':'pending','evidence':[],'approximation':''} for k in FIELDS}} for s in m['shots']]}
    path=d/'production_review.template.json';write(path,doc);return path


def validate(d,path=None):
    d=Path(d);path=Path(path) if path else d/'production_review.json';r=read(path);m=read(d/'reference.json');e=d/'production_evidence/evidence.json';ev=read(e)
    def need(ok,msg):
        if not ok: raise ValueError(msg)
    need(r.get('schema')=='production-review/v1','Invalid evidence review schema')
    need(r['reference_sha256']==digest(d/'reference.json') and r['evidence_sha256']==digest(e) and r['plan_sha256']==digest(d/'reference_plan.json'),'Evidence or plan review is stale')
    need(ev['reference_sha256']==r['reference_sha256'] and ev['source_sha256']==m['sha256'],'Evidence does not match reference')
    expected_images={x['path'] for s in m['shots'] for x in s['evidence']}|{p for c in ev['candidate_cuts'] for p in c['frames']}
    need(set(ev['image_hashes'])==expected_images,'Missing evidence image hashes')
    for p,h in ev['image_hashes'].items():
        f=(d/p).resolve();need(f.is_relative_to(d.resolve()) and digest(f)==h,f'Evidence image changed: {p}')
    need(isinstance(r.get('reviewer'),str) and bool(r['reviewer'].strip()),'Identify actual reviewer')
    need([x['source_frame'] for x in r['candidate_cuts']]==[x['source_frame'] for x in ev['candidate_cuts']],'Review every candidate cut')
    for c in r['candidate_cuts']:
        need(c['decision']=='not_a_cut' and isinstance(c['notes'],str) and c['notes'].strip(),'Unresolved candidate cut; if real, reanalyze with corrected cut list in a new project')
    need([s['shot_id'] for s in r['shots']]==[s['id'] for s in m['shots']],'Review all shots in order')
    for s,original in zip(r['shots'],m['shots']):
        allowed={x['path'] for x in original['evidence']}
        need(set(s['observations'])==set(FIELDS),f"{s['shot_id']}: missing observation categories")
        for k,v in s['observations'].items():
            need(isinstance(v['description'],str) and v['description'].strip(),f'{s["shot_id"]}: missing {k} description')
            need(v['confidence'] in ('observed','approximate','unknown','not_applicable'),f'{s["shot_id"]}: unresolved {k}')
            need(isinstance(v['evidence'],list) and set(v['evidence'])<=allowed,f'{s["shot_id"]}: invalid evidence paths')
            if v['confidence']=='observed' and k!='audio': need(bool(v['evidence']),f'{s["shot_id"]}: observed {k} needs reference frame evidence')
            if v['confidence'] in ('approximate','unknown'): need(isinstance(v['approximation'],str) and v['approximation'].strip(),f'{s["shot_id"]}: state treatment for {k}')
    return r
