"""One scene contract for structured geometry and trusted custom components."""
from visual_asset_engine.construction.contracts import *
from visual_asset_engine.modeling.construction_geometry import wall_parts
from visual_asset_engine.construction import declarative as decl
from pathlib import Path
import math
import copy
KINDS={'box','sphere','cylinder','lathe','profile','tube','mesh','wall','text','panel','custom','instance','donor','span','fabrication','metaball','curve'}
# Kinds whose emitted object is a mesh that can carry modifiers and projected UVs.
SURFACED={'box','sphere','cylinder','lathe','profile','tube','mesh','span','metaball','curve'}

def compile_recipe(root,d):
    fields(d,('schema','materials','components','cameras','relations'),('lights','timeline','rigs','scope'),'scene');require(d['schema']=='craft-scene/1','Unknown scene schema')
    require(isinstance(d['materials'],dict) and 0<len(d['materials'])<=256,'Invalid material palette');inputs=set()
    for k,m in d['materials'].items():
        ident(k);fields(m,('color',),('roughness','metallic','transmission','coat','variation','bump','scale','emission','image','style'),'material');vec(m['color'],3,0,1)
        for p in ('roughness','metallic','transmission','coat','variation','bump'):num(m.get(p,0),0,1)
        num(m.get('scale',8),.01,10000)
        if 'emission' in m:vec(m['emission'],4,0,100);require(max(m['emission'][:3])<=1,'Emission RGB outside 0..1')
        from .hero import validate_style;validate_style(m)
        if 'image' in m:inputs.add(m['image']);file(root,m['image'])
    cap=decl.component_cap(d);comps=rows(d['components'],'components',cap);require(comps,'No components');out=[];seen=set();logical={};materials=d['materials'];edited={};compiled_rigs=[]
    common=('position','rotation','material','group','stage','bevel','smooth','parent','stage_rung','geometry_role','organic_group')
    extra={'box':('size',),'sphere':('radius','scale'),'cylinder':('radius','depth','segments'),'lathe':('profile','segments'),'profile':('points','depth'),'tube':('points','radius'),'mesh':('vertices','faces','foundation','foundation_source','foundation_part','foundation_metres_per_stud','surface_fit','surface_body'),'wall':('start','end','height','thickness','base','openings','uv_projection','uv_scale'),'text':('body','size','depth','font','align'),'panel':('size','states'),'custom':('script','objects'),'instance':('of',),'donor':('path','parts','fit','finish','native'),'span':('anchors','section','embed'),'fabrication':('recipe','metres_per_stud'),'metaball':('balls','resolution','threshold'),'curve':('points','radii','bevel_resolution')}
    for k,c in comps.items():
        kind=c.get('kind');require(kind in KINDS,f'{k}: unknown kind');surfacing=('modifiers','uv_projection','uv_scale','hardsurface','tier') if kind in SURFACED else ();corner=('uvs','corner_uvs') if kind=='mesh' else ();fields(c,('id','kind','group'),common+extra[kind]+surfacing+corner,k);ident(c['group']);require(c.get('stage','structure') in STAGES,'Unknown component stage')
        require(c.get('parent') is None or c['parent'] in seen,'Parent must precede child');
        if c.get('parent'):require(STAGES.index(comps[c['parent']].get('stage','structure'))<=STAGES.index(c.get('stage','structure')),'Parent stage must precede child')
        vec(c.get('position',[0,0,0]));vec(c.get('rotation',[0,0,0]),3,-3600,3600);num(c.get('bevel',0),0,10)
        if kind not in ('custom','instance','donor','fabrication'):
            require(c.get('material') in materials,f'{k}: missing material')
            if kind!='panel' and 'image' in materials[c['material']]:require('uv_projection' in c or 'uvs' in c or 'corner_uvs' in c or 'foundation' in c or 'surface_fit' in c,f'{k}: textured {kind} needs UVs: set uv_projection, or mesh uvs/corner_uvs')
        require(c.get('stage_rung') is None or c['stage_rung'] in decl.RUNGS,f'{k}: stage_rung must be S0..S5')
        require(c.get('geometry_role') is None or c['geometry_role'] in decl.GEOMETRY_ROLES,f'{k}: unknown geometry_role')
        if 'organic_group' in c:ident(c['organic_group'])
        require(kind not in ('custom','fabrication','donor','wall') or not set(c)&{'geometry_role','organic_group'},f'{k}: {kind} geometry sets studio_geometry_role/studio_organic_group on its own objects')
        from .hero import validate_component;validate_component(c)
        if 'modifiers' in c:
            decl.validate_modifiers(c['modifiers'])
            textured=c.get('material') in materials and 'image' in materials[c['material']]
            require(not any(m['type']=='remesh' for m in c['modifiers']) or not (textured or set(c)&{'uv_projection','uvs','corner_uvs'}),f'{k}: remesh discards UVs; use it only on untextured components')
        if 'uv_projection' in c:require(c['uv_projection'] in decl.PROJECTIONS and not set(c)&{'uvs','corner_uvs','foundation','surface_fit'},f'{k}: choose one UV source');num(c.get('uv_scale',1),.001,1000)
        require('uv_scale' not in c or c.get('uv_projection')=='box',f'{k}: uv_scale applies to box projection only')
        if kind=='metaball':require(not set(c)&{'bevel'},'Metaball surface takes modifiers, not bevel');decl.validate_metaball(c)
        if kind=='curve':decl.validate_curve(c)
        if kind=='fabrication':
            require(not set(c)&{'material','bevel','smooth','parent'},'Fabrication owns its exact surfaces and topology')
            from .fabricated import validate as validate_fabrication
            _,paths=validate_fabrication(root,c);inputs.update(paths)
        if kind=='box':vec(c['size'],3,.0001,1000)
        if kind=='sphere':num(c['radius'],.0001,1000);vec(c.get('scale',[1,1,1]),3,.001,1000)
        if kind in ('cylinder','profile'):num(c['depth'],.0001,1000)
        if kind in ('cylinder','tube'):num(c['radius'],.0001,1000)
        if kind in ('profile','lathe','tube'):
            pts=c.get('points',c.get('profile'));require(isinstance(pts,list) and 2<=len(pts)<=2048,'Invalid profile/path');[vec(p,3 if kind=='tube' else 2) for p in pts]
            if kind=='profile':require(len(pts)>=3,'Profile needs three points')
        if 'segments' in c:require(type(c['segments']) is int and 3<=c['segments']<=256,'Invalid segments')
        if kind=='mesh':
            edit_paths=[x for x in ('foundation','surface_fit') if x in c]
            require(len(edit_paths)<=1,'Choose one mesh editing recipe per component')
            require('foundation_source' not in c or 'foundation' in c,'Foundation source requires a foundation edit');require(('foundation_part' in c)==('foundation_metres_per_stud' in c) and ('foundation_part' not in c or 'foundation_source' in c),'Native R6 source requires an explicit part and unit conversion');require(('surface_body' in c)==('surface_fit' in c),'Managed surface fitting requires an exact preceding body component')
            if edit_paths:
                require(not set(c)&{'vertices','faces','bevel','modifiers'},'Edited geometry owns its topology; no inline mesh, bevel or modifiers')
                edit_path=edit_paths[0];inputs.add(c[edit_path]);recipe=read(file(root,c[edit_path]))
                if edit_path=='foundation':
                    from visual_asset_engine.modeling.sculpt_pipeline.foundation import evaluate, validate_source
                    result=evaluate(recipe)
                    if 'foundation_source' in c:
                        inputs.add(c['foundation_source']);validate_source(recipe,read(file(root,c['foundation_source'])),c.get('foundation_part'),c.get('foundation_metres_per_stud'))
                else:
                    from rigging_engine.surface_fit import fit
                    from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
                    body=next((a for a in out if a['id']==c['surface_body']),None);require(body is not None and body['kind']=='mesh','Surface fitting requires a preceding explicit mesh body');require(not body.get('bevel',0) and not body.get('modifiers'),'Surface fitting requires evaluated body geometry without pending bevel or modifiers')
                    require(STAGES.index(body.get('stage','structure'))<=STAGES.index(c.get('stage','structure')),'Body must be built by garment stage')
                    require(not body.get('parent') and not c.get('parent') and all(v==0 for a in (body,c) for v in a.get('position',[0,0,0])+a.get('rotation',[0,0,0])),'Surface fit inputs must share an untransformed coordinate space')
                    exact=edited[body['id']]['geometry'] if body['id'] in edited else geometry({'vertices':body['vertices'],'faces':body['faces'],'uvs':None});require(geometry(recipe['body'])==exact,'Surface fit body does not match evaluated scene foundation')
                    result=fit(recipe)
                edited[k]=result
                require('image' not in materials[c['material']] or result['geometry'].get('uvs') is not None,f'{k}: textured mesh edit produced no UVs')
                c={**c,'vertices':result['geometry']['vertices'],'faces':result['geometry']['faces']}
            v=c['vertices'];f=c['faces'];require(3<=len(v)<=250000 and 1<=len(f)<=250000,'Mesh budget');[vec(p) for p in v]
            for face in f:require(isinstance(face,list) and 3<=len(face)<=128 and len(set(face))==len(face) and all(type(i)is int and 0<=i<len(v) for i in face),'Invalid face')
            require(not ('uvs' in c and 'corner_uvs' in c) and not (edit_paths and set(c)&{'uvs','corner_uvs'}),f'{k}: choose one UV source')
            if 'uvs' in c:decl.validate_uvs(c['uvs'],len(v),k+' uvs')
            if 'corner_uvs' in c:decl.validate_uvs(c['corner_uvs'],sum(map(len,f)),k+' corner_uvs')
        if kind=='wall':
            require(isinstance(c.get('openings',[]),list) and len(c.get('openings',[]))<=32,'Invalid aperture array');require(not set(c)&{'position','rotation','parent'},'Wall uses world endpoints/base');num(c.get('base',0),-1000,1000)
            children=wall_parts(c);require(children,'No solid wall cells');logical[k]=[x['id'] for x in children]
            for a in children:
                require(a['material'] in materials,'Unknown aperture material');require('image' not in materials[a['material']] or 'uv_projection' in c,f'{k}: textured wall part {a["id"]} needs uv_projection');out.append({**a,'group':c['group'],'stage':c.get('stage','structure'),'bevel':c.get('bevel',0),**{k:c[k] for k in ('uv_projection','uv_scale','stage_rung') if k in c}})
        elif kind=='text':
            text(c['body'],'exact lettering');num(c['size'],.0001,100);num(c.get('depth',0),0,1);require(c.get('align','CENTER') in ('LEFT','CENTER','RIGHT'),'Invalid text alignment')
            if 'font' in c:inputs.add(c['font']);file(root,c['font'])
        elif kind=='panel':
            vec(c['size'],2,.001,1000);require('image' in materials[c['material']],'Panel requires actual image material');states=c.get('states',[]);last=-1
            require(isinstance(states,list) and len(states)<=256,'Invalid state schedule')
            for key in states:
                fields(key,('frame','material'),label='display key');require(type(key['frame'])is int and key['frame']>last,'Display frames must increase');last=key['frame'];require(key['material'] in materials and 'image' in materials[key['material']],'State must have actual image');require({k:v for k,v in materials[key['material']].items() if k!='image'}=={k:v for k,v in materials[c['material']].items() if k!='image'},'Display states must share the same physical finish')
        elif kind=='donor':
            from visual_asset_engine.modeling.construction_donors import validate as validate_donor
            validate_donor(root,c,materials);inputs.add(c['path']);logical[k]=list(c['parts'].values())
        elif kind=='span':
            require(not set(c)&{'position','rotation','parent','bevel','modifiers'},'Measured span owns its geometry/transform; use explicit custom member for other modifiers')
            anchors=c['anchors'];require(isinstance(anchors,list) and len(anchors)==2,'Span requires two anchors');vec(c['section'],2,.0001,1000);vec(c['embed'],2,0,100)
            for a in anchors:
                fields(a,('component','fraction'),label='span anchor');target=a['component'];require(target in seen,'Span neighbour must precede member');require(STAGES.index(comps[target].get('stage','structure'))<=STAGES.index(c.get('stage','structure')),'Span neighbour must be built by member stage');q=vec(a['fraction'],3,0,1);require(any(x in (0,1) for x in q),'Span anchor must be on bounding-box boundary')
            require(anchors[0]['component']!=anchors[1]['component'],'Span neighbours must differ')
        elif kind=='custom':
            require(not set(c)&{'position','rotation','material','bevel','smooth','parent'},'Custom geometry owns transforms/materials explicitly');inputs.add(c['script']);file(root,c['script']);require(isinstance(c['objects'],list) and c['objects'] and len(set(c['objects']))==len(c['objects']),'Custom output names required');[ident(x) for x in c['objects']];logical[k]=c['objects']
        elif kind=='instance':
            require(c['of'] in seen and len(logical[c['of']])==1 and comps[c['of']]['kind'] not in ('custom','instance','wall','panel','donor','span','fabrication') and not comps[c['of']].get('parent'),'Instance requires preceding single native component');require(STAGES.index(comps[c['of']].get('stage','structure'))<=STAGES.index(c.get('stage','structure')),'Prototype must be available')
            require('material' not in c,'Instances retain prototype material')
        if kind!='wall':out.append(c);logical.setdefault(k,[k])
        seen.add(k)
    names=[x for v in logical.values() for x in v];[ident(n) for n in names];require(len(names)==len(set(names)),'Duplicate emitted object names')
    aux_names=[n for c in out if c['kind']=='donor' and 'native' in c for n in [*c['native']['auxiliaries'].values(),c['native']['anchor']]]
    require(len(names+aux_names)==len(set(names+aux_names)) and not set(aux_names)&{'Craft','_Craft_Lighting'},'Native donor auxiliary conflicts with emitted geometry')
    names+=aux_names
    require(not set(names)&{'Craft','_Craft_Lighting'},'Reserved object name');require(len(names)<=cap,f'Expanded geometry budget of {cap} exceeded')
    for c in out:
        if c.get('parent'):require(len(logical[c['parent']])==1,'Parent needs one object')
    cams=rows(d['cameras'],'cameras',64);require(cams,'At least one explicit review camera required')
    for k,c in cams.items():
        fields(c,('id','position','target','size','projection'),('lens','ortho_scale','frame','source','landmarks'),'camera');a,b=vec(c['position']),vec(c['target']);require(math.dist(a,b)>.001,'Camera coincides with target');require(c['projection'] in ('PERSP','ORTHO'),'Unknown projection');num(c.get('lens',50),5,300);num(c.get('ortho_scale',5),.01,1000);require(isinstance(c['size'],list) and len(c['size'])==2 and all(type(v)is int and 64<=v<=4096 for v in c['size']),'Invalid image dimensions')
    for k,l in rows(d.get('lights',[]),'lights',64).items():
        decl.validate_light(l)
    for k,r in rows(d['relations'],'relations').items():
        fields(r,('id','kind','a','b','tolerance'),('distance','axis','side'),'relation');require(r['a'] in comps and r['b'] in comps and r['a']!=r['b'],'Unknown relation endpoints');num(r['tolerance'],0,100);require(r['kind'] in ('support','clearance','aligned','mount'),'Unknown relation')
        if r['kind']=='clearance':num(r['distance'],.0001,1000)
        if r['kind'] in ('aligned','mount'):require(type(r['axis'])is int and 0<=r['axis']<=2,'Invalid alignment axis')
        if r['kind']=='mount':require(type(r.get('side'))is int and r['side'] in (-1,1),'Mount side is -1 or +1')
    from production_engine.time_contracts import validate_clock
    timeline=validate_clock(d.get('timeline',{'fps':24,'start':0,'end':1}),cams,root)
    if 'audio' in timeline:
        inputs.add(timeline['audio']['path'])
        if 'transcript' in timeline['audio']:inputs.add(timeline['audio']['transcript'])
    for c in out:
        if c['kind']=='panel':require(all(timeline['start']<=x['frame']<timeline['end'] for x in c.get('states',[])),'Panel state outside clock')
        if c['kind']=='donor' and 'native' in c:
            require(c['native']['frames'] in ([timeline['start']],list(range(timeline['start'],timeline['end']))),'Native donor frames must match the authored local clock')
    for c in cams.values():
        require(type(c.get('frame',timeline['start']))is int and timeline['start']<=c.get('frame',timeline['start'])<timeline['end'],'Camera frame outside clock')
        for k,l in rows(c.get('landmarks',[]),'landmarks',128).items():
            fields(l,('id','world','pixel','tolerance_px'),label='landmark');vec(l['world']);vec(l['pixel'],2,0,4096);num(l['tolerance_px'],.01,4096);require('source' in c,'Landmarks require a source view')
    from rigging_engine.construction import validate_rig
    rig_meshes=set();attached=set()
    for key,r in rows(d.get('rigs',[]),'rigs',32).items():
        r=copy.deepcopy(r);use_foundation=r.pop('foundation_skin',False);require(type(use_foundation)is bool,'foundation_skin must be boolean');require('explicit_weights' not in r,'Explicit weights are compiled from foundation attributes, not supplied as unbound rig data')
        if use_foundation:
            mesh=r['mesh'];require(mesh in edited and 'weights' in edited[mesh].get('attributes',{}),'Foundation skin requires evaluated foundation weights')
            c=comps[mesh];require(not c.get('parent') and all(x==0 for x in c.get('position',[0,0,0])+c.get('rotation',[0,0,0])),'Foundation skin and bones must share the same untransformed coordinate space')
            require(r.get('regions',[])==[],'Foundation skin cannot override authored weight regions');attrs=edited[mesh]['attributes'];r['explicit_weights']=attrs['weights'];r['regions']=[]
            shapes=rows(r.get('shapes',[]),'foundation shape keys',32);require(set(shapes)==set(attrs.get('shapes',{})),'Declare key schedules for every retained foundation shape')
            for n,shape in shapes.items():
                require(shape.get('deltas')==[],'Foundation shape deltas come from the evaluated attribute transfer');shape['deltas']=[{'vertex':i,'offset':v} for i,v in enumerate(attrs['shapes'][n]) if any(x!=0 for x in v)]
        compiled_rigs.append(r)
        validate_rig(r,comps,timeline);require(key not in names and r['mesh'] not in rig_meshes and len(logical[r['mesh']])==1,'Duplicate rig or mesh, or composite mesh');rig_meshes.add(r['mesh']);require(comps[r['mesh']]['kind'] in ('mesh','custom') and STAGES.index(comps[r['mesh']].get('stage','structure'))<=STAGES.index('performance'),'Rig needs finalized mesh by performance')
        for a in r.get('attachments',[]):
            n=a['object'];require(n not in attached and len(logical[n])==1 and STAGES.index(comps[n].get('stage','structure'))<=STAGES.index('performance') and not comps[n].get('parent'),'Invalid attachment component');attached.add(n)
    require(not (rig_meshes&attached),'Skin meshes cannot also be rigid attachments')
    for k,result in edited.items():
        attrs=result.get('attributes',{});require(not (attrs.get('weights') or attrs.get('shapes')) or any(r['mesh']==k and 'explicit_weights' in r for r in compiled_rigs),'Retained foundation skin/shape attributes require a foundation_skin rig')
    result={'components':out,'logical':logical,'inputs':sorted(inputs),'timeline':timeline.to_dict(),'source':d}
    if edited:result.update(edited=edited,rigs=compiled_rigs)
    return result
