"""Actual structural-method lineage and a concise specialist discovery surface.

A changed vertex array, a technique label, and an opaque Python script do not
establish sculpting. Only verified editing operations earn that description.
"""
from . import kernel as K


def structural(scene, *, edited=None, objects=None, components=None):
    # Use only the primary structural layer. A new detail/accessory does not turn
    # an unchanged elementary foundation into a different modelling method.
    structural=[c for c in scene['components'] if c.get('stage','structure')=='structure' and (objects is None or c['id'] in objects)]
    if components:
        mapped=[c for c in structural if c['id'] in components]
        if mapped:structural=mapped
    families={};edited=edited or {}
    for c in structural:
        n=c['id'];k=c['kind'];family='assembly'
        if k=='mesh' and 'foundation' in c:
            row=edited.get(n,{})
            evidence=row.get('evidence',{})
            if row.get('pass',True) and any(op['tool']!='subdivide' and op['input_sha256']!=op['output_sha256'] for op in evidence.get('operations',[])) and evidence.get('base_geometry_sha256')!=evidence.get('geometry_sha256'):
                family='sculpt'
        elif k=='donor':family='donor'
        elif k in ('wall','span','profile','lathe'):family='structured_form'
        # Inline polygon meshes and opaque custom scripts remain assembly for
        # this conservative classifier; no claim about artistic quality is made.
        families[n]=family
    return families


def primary_components(spec, mapped):
    return {r['component'] for r in spec['requirements'] if r['id'] in mapped and r['mandatory']}


def planned(ctx):
    return structural(ctx['compiled']['source'],edited=ctx['compiled'].get('edited',{}),components=primary_components(ctx['spec'],ctx['request']['requirement_map']))


def actual(scene,spec,manifest,native,reopened):
    return structural(scene,edited=reopened.get('edited',{}),objects=native['state']['objects'],components=primary_components(spec,manifest['requirement_map']))


def registry_family(dep):
    if dep.get('atelier',{}).get('foundation_edits'):return 'sculpt'
    if 'custom_sculpted_geometry' in dep.get('capabilities',[]):return 'sculpt'
    if dep.get('atelier'):return 'calibrated_foundation'
    if 'authored_architecture' in dep.get('capabilities',[]):return 'structured_form'
    return 'registered_asset'


def signature(methods):return frozenset(methods.values())


def distinct(a,b):
    # A structural assembly with a trivial additional operation is not enough:
    # both candidates must have at least one genuinely exclusive core family.
    x,y=signature(a),signature(b)
    return bool(x-y and y-x or any(a[k]!=b[k] for k in a.keys()&b.keys()))


def discover(s,sid,*,include_foundations=True):
    from .design_selection import context
    from . import tool_selection as T
    import settings
    c=context(s)[sid];kind=c['subject']['kind'];runtime=bool(settings.blender_exe(required=False))
    groups={
        'registered_asset':{'instruments':['exact registry inspection'],'prerequisites':['compatible registered revision','rights','Blender']},
        'assembly':{'instruments':['construction component operations','visual model'],'prerequisites':['authored geometry','Blender']},
        'donor':{'instruments':['construction donor adaptation','visual foundation-edit'],'prerequisites':['authorized donor mesh','Blender']},
        'sculpt':{'instruments':['visual foundation-edit','visual native-sculpt','visual native-foundation-edit','visual native-foundation-retopo'],'prerequisites':['suitable geometry','region/mesh recipe','Blender']},
    }
    if kind in ('character','articulated_rig'):
        from character_engine.foundation_catalog import catalog
        groups['calibrated_foundation']={'instruments':['visual foundation-catalog','character_studio build','visual native-foundation-inspect'],'prerequisites':['compatible anatomy','authorized installed foundation','reviewed calibration','Blender'],'foundations':catalog()['foundations'] if include_foundations else []}
        groups['sculpt']['instruments']+=['visual sculpt-rig','visual native-foundation-rig','atelier.foundation_edits']
    if kind in ('prop','set','character','articulated_rig'):
        groups['structured_form']={'instruments':['profile/lathe/wall/span construction','tools world','tools world-reconstruct','tools world-fit'] if kind=='set' else ['profile/lathe construction','visual model'],'prerequisites':['measured design or suitable profile','Blender']}
    if kind=='effect':groups={'registered_asset':{'instruments':['native timed effect','cinematic comparison'],'prerequisites':['compatible effect','Blender']}}
    for row in groups.values():row['native_runtime_configured']=runtime
    return groups


def template(groups):return {k:{'decision':'pending','reason':'','evidence':[]} for k in groups}


def review_discovery(rows,groups,proofs,*,failed=()):
    from .art_direction import observation
    K.need(isinstance(rows,dict) and set(rows)==set(groups),'Account for each relevant specialist methodology, including calibrated foundations when applicable')
    supported={k:set() for k in groups}
    for proof in proofs:
        for family in signature(proof['methods']):
            if family in supported:supported[family].add(proof['run'])
    failures={k:{p['run'] for p in failed if k in signature(p['methods'])} for k in groups}
    for k,r in rows.items():
        K.fields(r,('decision','reason','evidence'));observation(r['reason'],'methodology rationale')
        K.need(r['decision'] in ('tested','not_applicable','blocked'),'Resolve specialist methodology '+k)
        refs=r['evidence'];K.need(isinstance(refs,list) and all(isinstance(x,str) for x in refs) and len(refs)==len(set(refs)),'Invalid methodology trial references')
        if r['decision']=='tested':K.need(refs and set(refs)<=supported[k],'Methodology claim lacks matching evaluated structural operation: '+k)
        elif r['decision']=='blocked' and refs:K.need(set(refs)<=failures[k] and not supported[k],'Blocked methodology must cite verified failed native trials: '+k)
        else:K.need(not refs and not supported[k] and not failures[k],'Executed methodology cannot be silently excluded: '+k)
    return rows
