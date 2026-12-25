"""Resolve one section's technical capabilities into staged evidence obligations."""
from pathlib import Path
from visual_asset_engine.construction.contracts import require, read, STAGES
CATALOG=read(Path(__file__).resolve().parent/'knowledge/techniques.json')

def resolve(selected):
    require(isinstance(selected,list) and selected and len(selected)==len(set(selected)),'Choose distinct techniques');require(all(x in CATALOG for x in selected),'Unknown technique')
    for role in ('style','genre'):
        require(sum(CATALOG[x]['role']==role for x in selected)<=1,f'Choose one {role} per section; split distinct visual/functional treatments into sections')
    ordered=[];visiting=set()
    def visit(name):
        require(name not in visiting,'Technique dependency cycle')
        if name in ordered:return
        visiting.add(name)
        for dep in CATALOG[name]['requires']:visit(dep)
        visiting.remove(name);ordered.append(name)
    for k in ['blender-director',*selected,'evidence-review']:visit(k)
    return ordered

def obligations(sections,stage,active_stages):
    idx=STAGES.index(stage);out={}
    for s in sections:
        for k in resolve(s['techniques']):
            t=CATALOG[k];first=t['stage']
            if first=='performance' and first not in active_stages:first='final'
            if STAGES.index(first)<=idx:out[s['id']+':'+k]=t['review']
    return out
