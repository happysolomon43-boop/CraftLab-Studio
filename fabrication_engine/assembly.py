"""Information provenance, dimensional assemblies and protected artistic identity.

Assembly relations are analytic AABB measurements in fabrication coordinates
(studs). They are not mesh contact or native performance certification.
"""
import math
from .contracts import fields, require, identifier, number, text, integer
from visual_asset_engine.modeling.construction_geometry import aabb, relation

ART_DIRECTION_DIMENSIONS=('visual_identity','form','surface','performance','cinematic','fidelity','craftsmanship')

def validate_contract(spec):
    from .publication import token
    from .surfaces import triangles
    result={}
    if 'art_direction' in spec:
        DIMENSIONS=ART_DIRECTION_DIMENSIONS
        direction=spec['art_direction']
        fields(direction,DIMENSIONS,label='carrier artistic direction')
        for k,row in direction.items():
            fields(row,('description','basis','source_ids'),label='artistic '+k)
            text(row['description'],k)
            require(row['basis'] in ('authored','observed','stated'),'Unknown artistic basis')
            ids=row['source_ids'];require(isinstance(ids,list) and all(isinstance(x,str) and x for x in ids) and len(set(ids))==len(ids),'Invalid artistic source identifiers')
            require(row['basis']=='authored' or ids,'Source-backed artistic intent requires sources')
        result['art_direction_sha256']=token(direction)
    if 'information' in spec:
        info=fields(spec['information'],('purpose','sources','protected_content'),label='information contract')
        text(info['purpose'],'information purpose')
        src=info['sources'];require(isinstance(src,dict) and len(src)<=128,'Invalid information sources')
        for key,row in src.items():
            identifier(key);fields(row,('description','basis'),('resource',),'information source')
            text(row['description'],'source description')
            require(row['basis'] in ('observed','stated','estimated','authored'),'Unknown information basis')
            if 'resource' in row:require(row['resource'] in spec['resources'],'Information source references unknown resource')
        protected=info['protected_content'];require(isinstance(protected,list) and len(protected)<=128,'Invalid protected content')
        from .layout import expand
        seen=set()
        for row in protected:
            fields(row,('artwork','layer','text','source_ids'),label='protected wording')
            key=(row['artwork'],row['layer']);require(key not in seen,'Duplicate protected wording');seen.add(key)
            require(key[0] in spec['artworks'],'Unknown protected artwork');identifier(key[1])
            text(row['text'],'protected wording',8192)
            ids=row['source_ids'];require(isinstance(ids,list) and ids and all(isinstance(x,str) and x in src for x in ids) and len(set(ids))==len(ids),'Protected wording needs explicit information sources')
        result['information_sha256']=token(info)
    if 'assembly' in spec:
        assembly=fields(spec['assembly'],('unit','parts','relations'),('metres_per_unit',),label='assembly')
        unit=assembly['unit']
        require(unit in ('m','stud'),"Assembly unit must be 'm' or 'stud'")
        default_mpu=1.0 if unit=='m' else 0.28
        mpu=number(assembly.get('metres_per_unit',default_mpu),1e-6,1000,'metres_per_unit')
        if unit=='m':require(abs(mpu-1.0)<=1e-9,"Metric assembly metres_per_unit must be 1.0")
        result['unit']=unit;result['metres_per_unit']=mpu
        components=spec['components'];require(isinstance(components,list) and 1<=len(components)<=256,'Invalid physical components')
        ids={identifier(c.get('id')) for c in components};require(len(ids)==len(components),'Duplicate physical component')
        parts=assembly['parts'];require(isinstance(parts,dict) and set(parts)==ids,'Assembly must name every physical component')
        for key,row in parts.items():
            fields(row,('role','purpose'),label='assembly part')
            require(row['role'] in ('structure','surface','optical','mechanism','detail','fastener','control'),'Unknown component role');text(row['purpose'],'part purpose')
        boxes={c['id']:aabb([p for _,_,points,_ in triangles(c) for p in points]) for c in components}
        relations=assembly['relations'];require(isinstance(relations,list) and len(relations)<=256,'Assembly relation budget exceeded')
        rows={};names=set()
        for row in relations:
            fields(row,('id','kind','a','b','tolerance'),('axis','side','distance'),'assembly relation')
            name=identifier(row['id']);require(name not in names,'Duplicate assembly relation');names.add(name)
            require(row['a'] in ids and row['b'] in ids and row['a']!=row['b'],'Invalid assembly relation participants')
            number(row['tolerance'],0,100,'assembly tolerance');kind=row['kind']
            require(kind in ('support','clearance','mount','aligned'),'Unknown assembly relation')
            expected={'support':set(),'clearance':{'distance'},'mount':{'axis','side'},'aligned':{'axis'}}[kind]
            require((set(row)&{'axis','side','distance'})==expected,'Incorrect relation parameters')
            if 'axis' in row:integer(row['axis'],0,2,'assembly axis')
            if 'side' in row:require(type(row['side']) is int and row['side'] in (-1,1),'Mount side must be -1 or 1')
            if 'distance' in row:number(row['distance'],0,200,'assembly clearance')
            passed,metrics=relation(row,boxes);require(passed,'Assembly relation failed: '+name)
            rows[name]={'kind':kind,'measurement':'analytic_aabb','metrics':metrics}
        result['parts']=parts;result['bounds']=boxes;result['relations']=rows
    return result

def verify_information(authored,expanded,reports=None):
    """Check protected wording in every reachable generated frame of its carrier."""
    if 'information' not in authored:return
    from .layout import expand
    for row in authored['information']['protected_content']:
        names={row['artwork']}
        for surface,p in authored.get('programs',{}).items():
            if p.get('delivery')!='stream' and authored['surfaces'][surface].get('artwork')==row['artwork']:
                names.update(expanded['displays'][surface]['states'].values())
        for name in names:
            layers=expand(expanded['artworks'][name])['layers'] if reports is None else reports[name]['layers']
            found=[l for l in layers if l['id']==row['layer']]
            require(len(found)==1 and found[0]['kind']=='text' and found[0]['text']==row['text'],'Protected wording differs in '+name+'/'+row['layer'])
