"""Protected, style-neutral artistic intent and subject-specific review criteria.

Observations remain authored judgments. Neither a methodology label nor a native
mechanical receipt is an artistic verdict.
"""
from . import kernel as K

DIMENSIONS=('visual_identity','form','surface','performance','cinematic','fidelity','craftsmanship')


def validate(d, src, *, required=False):
    direction=d.get('art_direction')
    if direction is None:
        K.need(not required,'Register explicit art_direction before production; use the existing design revision for a legacy project')
        return None
    K.fields(direction,DIMENSIONS,label='art direction')
    ids={r['id'] for r in src['sources']}
    for name,row in direction.items():
        K.fields(row,('description','basis','source_ids'),label='art direction '+name)
        K.text(row['description'],name+' direction');K.need(row['basis'] in ('stated','observed','authored'),'Art direction must distinguish user/source facts from creative decisions')
        refs=row['source_ids'];K.need(isinstance(refs,list) and all(isinstance(x,str) for x in refs) and len(refs)==len(set(refs)) and set(refs)<=ids,'Unknown art direction source')
        K.need(row['basis']=='authored' or bool(refs),'Stated/observed artistic direction requires a protected source')
    return direction


def criteria(s,sid,stage):
    from .design_selection import context
    from visual_asset_engine.construction.contracts import STAGES
    p=s['contract']['progressive'];d=p['design'];c=context(s)[sid];sub=c['subject'];kind=sub['kind'];idx=STAGES.index(stage)
    direction=validate(d,p['source'],required=True)
    names=['visual_identity','form','fidelity','craftsmanship']
    if idx>=STAGES.index('surface'):names.append('surface')
    if idx>=STAGES.index('performance'):names.append('performance')
    prompts={
        'character':'Recognizable intended identity, silhouette, proportions, body/face structure and coherent forms at this depth; do not assume realistic or continuous anatomy.',
        'articulated_rig':'Intended species or mechanism, primary volumes, landmark relationships and articulation-appropriate structure; distinguish rigid from deformable design.',
        'prop':'Distinctive silhouette, scale, structural relationships, component purpose and intended form.',
        'set':'Spatial scale, layout, architectural identity, openings and meaningful structural relationships.',
        'effect':'Intended shape, scale, atmosphere and visual behaviour.'}
    result={k:{'direction':direction[k],'focus':prompts[kind] if k=='form' else 'Judge this subject against the protected direction at the current construction depth; do not reward complexity for its own sake.'} for k in names}
    result['subject_identity']={'direction':sub['description'],'focus':prompts[kind]}
    # Exact subject requirements are not replaced with generic scoring categories.
    for key,r in c['facts'].items():
        if not key.startswith('requirement:'):continue
        needstage={'identity':'structure','geometry':'structure','content':'surface','material':'surface','function':'performance'}.get(r['kind'])
        if needstage and idx>=STAGES.index(needstage):result[key]={'direction':r,'focus':'Inspect the relevant intrinsic aspect now; contextual interaction remains a later production responsibility.'}
    return result


def observation(value,label):
    K.text(value,label)
    K.need(len(value.strip().split())>=4 and value.strip().casefold() not in ('looks good to me','all requirements are satisfied'),'Specific '+label+' required')


def assess(rows,expected,*,allow_deficit=False):
    K.need(isinstance(rows,dict) and set(rows)==set(expected),'Review every applicable artistic criterion at this depth')
    deficits=[]
    for k,x in rows.items():
        K.fields(x,('status','observation'),label='artistic criterion '+k)
        K.need(x['status'] in ('satisfies','deficit'),'Unresolved artistic criterion: '+k);observation(x['observation'],k+' observation')
        if x['status']=='deficit':deficits.append(k)
    K.need(allow_deficit or not deficits,'Unresolved artistic criteria: '+', '.join(deficits))
    return deficits
