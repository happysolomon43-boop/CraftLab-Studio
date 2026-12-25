"""Independent intended facts linked to actual scene and native receipts."""
from visual_asset_engine.construction.contracts import *


def validate(a,component,compiled,root):
    kind=a.get('kind');src=compiled['source'];logical=rows(src['components'],'components');c=logical[component]
    if kind=='text':
        fields(a,('kind','value'),label='text assertion');text(a['value']);require(c['kind']=='text' and c['body']==a['value'],'Required exact text differs from recipe: '+component)
    elif kind=='image':
        fields(a,('kind','frame','sha256'),label='image assertion');require(c['kind']=='panel','Image assertion needs a physical panel');f=a['frame'];tl=compiled['timeline'];require(type(f)is int and tl['start']<=f<=tl['end'],'Image frame outside timeline');require(isinstance(a['sha256'],str) and re.fullmatch('[0-9a-f]{64}',a['sha256']),'Invalid image fingerprint');mat=c['material']
        for key in c.get('states',[]):
            if key['frame']<=f:mat=key['material']
        require(sha(file(root,src['materials'][mat]['image']))==a['sha256'],'Required image differs from recipe: '+component)
    elif kind=='fabrication':
        fields(a,('kind','sha256'),label='fabrication source assertion');require(c['kind']=='fabrication' and sha(file(root,c['recipe']))==a['sha256'],'Fabrication source differs')
    elif kind=='fabrication_text':
        fields(a,('kind','artwork','layer','value'),label='fabrication text assertion');require(c['kind']=='fabrication','Fabrication text requires a fabricated carrier');ident(a['artwork']);ident(a['layer']);text(a['value'])
        from fabrication_engine.layout import expand
        recipe=read(file(root,c['recipe']));require(a['artwork'] in recipe['artworks'],'Unknown fabricated artwork')
        layers=expand(recipe['artworks'][a['artwork']])['layers']
        actual=[l.get('text') for l in layers if l['id']==a['layer'] and l['kind']=='text']
        require(actual==[a['value']],'Required fabricated text differs from authored recipe')
    elif kind=='donor':
        fields(a,('kind','sha256'),label='donor assertion');require(c['kind']=='donor' and sha(file(root,c['path']))==a['sha256'],'Required donor bytes differ from recipe: '+component)
    elif kind=='span':
        fields(a,('kind','neighbours'),label='span assertion');require(c['kind']=='span' and isinstance(a['neighbours'],list) and len(a['neighbours'])==2 and set(a['neighbours'])=={x['component'] for x in c['anchors']},'Required span neighbours differ: '+component)
    elif kind=='dimension':
        fields(a,('kind','axis','value','tolerance'),label='dimension assertion');require(type(a['axis'])is int and 0<=a['axis']<=2,'Invalid dimension axis');num(a['value'],.000001,1000);num(a['tolerance'],0,100)
    elif kind=='relation':
        fields(a,('kind','id'),label='relation assertion');rs=rows(src['relations'],'relations');require(a['id'] in rs and component in (rs[a['id']]['a'],rs[a['id']]['b']),'Unbound relation assertion')
    elif kind=='motion':
        fields(a,('kind','frames','minimum_displacement'),label='motion assertion');tl=compiled['timeline'];f=a['frames'];require(isinstance(f,list) and 2<=len(f)<=256 and len(set(f))==len(f) and all(type(x)is int and tl['start']<=x<=tl['end'] for x in f),'Invalid motion sample frames');num(a['minimum_displacement'],.000001,1000)
    elif kind=='rig':
        fields(a,('kind','id'),label='rig assertion');rigs=rows(src.get('rigs',[]),'rigs');require(a['id'] in rigs and rigs[a['id']]['mesh']==component,'Unbound rig assertion')
    else:raise ValueError('Unknown assertion kind')


def check(a,component,report):
    kind=a['kind']
    if kind=='text':return report['content'].get(component,{}).get('pass') is True and report['content'][component].get('text')==a['value']
    if kind=='image':return any(x['frame']==a['frame'] and x['sha256']==a['sha256'] and x['pass'] for x in report['content'].get(component,{}).get('samples',[]))
    if kind=='fabrication':
        row=report.get('fabrication',{}).get(component,{});return row.get('pass') is True and row.get('recipe_sha256')==a['sha256']
    if kind=='fabrication_text':
        row=report.get('fabrication',{}).get(component,{});return row.get('pass') is True and row.get('text',{}).get(a['artwork'],{}).get(a['layer'])==a['value']
    if kind=='donor':
        row=report.get('donors',{}).get(component,{});return row.get('pass') is True and row.get('source_sha256')==a['sha256']
    if kind=='span':
        row=report.get('spans',{}).get(component,{});return row.get('pass') is True and set(row.get('contacts',{}))==set(a['neighbours']) and all(row['contacts'].values())
    if kind=='dimension':
        box=report['boxes'].get(component);return box is not None and abs(box[1][a['axis']]-box[0][a['axis']]-a['value'])<=a['tolerance']
    if kind=='relation':return report['relations'].get(a['id'],{}).get('pass') is True
    if kind=='motion':
        samples=report.get('motion',{}).get(component,[]);return any(x['frames']==a['frames'] and x['max_displacement']>=a['minimum_displacement'] for x in samples)
    if kind=='rig':return a['id'] in report['rigs'] and not report['rigs'][a['id']]['errors'] and bool(report['rigs'][a['id']]['samples'])
    return False
