"""Deterministic evidence flags for staging continuity and composition; never approval."""
import math


def review(plan,sets=None):
    flags=[];last=None
    def flag(i,code,**data):flags.append({'beat':i,'code':code,**data})
    for i,b in enumerate(plan['beats']):
        places=b.get('place',{});shots=b.get('shots',[]);roles=set(places);end={r:list(p[:2]) for r,p in places.items()}
        for a in b.get('do',[]):
            if a.get('do') in ('walk','run') and a.get('who') in end and isinstance(a.get('to'),list) and len(a['to'])==2:end[a['who']]=a['to']
        if sets and b.get('set') in sets:
            meta=sets[b['set']];bounds=meta.get('stage') if isinstance(meta,dict) else None
            if isinstance(bounds,(list,tuple)) and len(bounds)==4:
                for r,p in places.items():
                    if not bounds[0]<=p[0]<=bounds[2] or not bounds[1]<=p[1]<=bounds[3]:flag(i,'outside_stage',actor=r)
        for r,p in places.items():
            for s,q in places.items():
                if r<s and math.dist(p[:2],q[:2])<2:flag(i,'actor_overlap_risk',actors=[r,s])
        for shot in shots:
            on=shot.get('on');on=[on] if isinstance(on,str) else on
            if isinstance(on,list) and len(on)>1 and shot.get('size')=='close':flag(i,'tight_group_framing',actors=on)
        if last and last[0]==b.get('set'):
            for r in sorted(roles&set(last[1])):
                distance=math.dist(places[r][:2],last[1][r])
                if distance>1.5:flag(i,'same_set_position_jump',actor=r,distance=distance)
                old=last[2].get(r);new=b.get('outfit_assets',{}).get(r,plan['cast'].get(r));
                if old and old!=new:flag(i,'same_set_wardrobe_change',actor=r)
        last=(b.get('set'),end,{r:b.get('outfit_assets',{}).get(r,plan['cast'].get(r)) for r in roles})
    return {'schema':'director-continuity/v1','flags':flags,'requires_review':True,'limits':'Staging and continuity heuristics; not semantic or rendered visual acceptance.'}
