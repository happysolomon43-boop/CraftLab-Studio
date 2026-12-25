"""Inspect native scene geometry before approval; bounded camera-only repairs."""
from collections import Counter
from pathlib import Path
import copy,re
from reference_engine.common import digest,read,write
from reference_engine.runtime import load_clip


def inspect_beat(d,doc,index):
    fps,segments,frames_of,build=load_clip(d,doc);s=build(index);data=s.bake(fps)
    _,a,z,*_=segments[index];start,end=frames_of(a,z)
    if len(data['frames'])!=end-start:raise ValueError('Staging bake differs from immutable frame clock')
    import shot_check
    qc=copy.copy(s);qc.props=data['props']
    return (list(data.get('motion_report',{}).get('issues',[]))+list(data.get('physics_report',{}).get('issues',[]))+
            [f'COLLISION {a} + {b} at {t:.2f}s ({ov:.2f} studs)' for t,a,b,ov in s.collisions()]+shot_check.check(qc))


def camera_codes(messages):
    # Compare types/subjects without treating a slightly different measured angle
    # or overlap magnitude as a newly solved issue. Keep other messages exact.
    out=Counter()
    for m in messages:
        x=re.search(r'\b(EDGE|TINY|BACK|INSIDE|BLOCK|PROP):\s*(.*)',m)
        if x:
            key=(x[1],re.sub(r'\d+(?:\.\d+)?','<n>',x[2]));out[key]+=1
        else:out[('other',m)]+=1
    return out


def alternatives(camera):
    if camera.get('keys') or not isinstance(camera.get('on'),(str,list)):return []
    size=camera.get('size');az=camera.get('az',0)
    if type(az) not in (int,float) or not -180<=az<=180:return []
    out=[]
    if size in ('close','medium'):out.append({**camera,'size':{'close':'medium','medium':'wide'}[size]})
    if size=='wide':out.append({**camera,'size':'medium'})
    for delta in (-15,15,-30,30):
        if -180<=az+delta<=180:out.append({**camera,'az':az+delta})
    return out


def repair(d,apply=False):
    d=Path(d);p=d/'reference_plan.json';h=digest(p);doc=read(p);rows=[]
    for n,b in enumerate(doc['beats']):
        initial=inspect_beat(d,doc,n);remaining=initial;attempts=[];old=copy.deepcopy(b['shots']);best=old
        counts=camera_codes(initial)
        # A deliberate rear view is not a technical failure that should automatically be changed.
        eligible=any(k[0] in ('EDGE','TINY','INSIDE','BLOCK','PROP') for k in counts)
        if apply and eligible and len(old)==1:
            for candidate in alternatives(old[0]):
                trial=copy.deepcopy(doc);trial['beats'][n]['shots']=[candidate]
                try:issues=inspect_beat(d,trial,n)
                except ValueError as exc:attempts.append({'camera':candidate,'rejected':str(exc)});continue
                new=camera_codes(issues);previous=camera_codes(remaining)
                # No new issue type/subject and strict decrease in technical defects.
                technical=lambda c:sum(v for k,v in c.items() if k[0] in ('EDGE','TINY','INSIDE','BLOCK','PROP'))
                accepted=not (new-previous) and technical(new)<technical(previous)
                attempts.append({'camera':candidate,'issues':issues,'accepted_as_best':accepted})
                if accepted:best=[candidate];remaining=issues
                if not technical(camera_codes(remaining)):break
        b['shots']=best
        rows.append({'shot_id':b['shot_id'],'initial_issues':initial,'remaining_issues':remaining,'camera_changed':best!=old,'attempts':attempts})
    if digest(p)!=h:raise ValueError('Plan changed during native staging inspection')
    if any(r['camera_changed'] for r in rows):write(p,doc)
    report={'schema':'native-staging-quality/v1','source_plan_sha256':h,'plan_sha256':digest(p),'shots':rows,'requires_review':True,'limits':'Native sampled camera/geometry checks, not rendered visual acceptance; no source timing, performance or approval modified.'};write(d/'staging_quality.json',report);return report
