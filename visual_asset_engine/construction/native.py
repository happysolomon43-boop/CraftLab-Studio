"""Studio-native construction worker; metre-space diagnostics, not publication."""
import argparse,sys,os,math,json,hashlib,tempfile
from pathlib import Path,PurePath
from visual_asset_engine.construction.contracts import *
from visual_asset_engine.construction import declarative as decl
from visual_asset_engine.construction.recipe import compile_recipe
from visual_asset_engine.modeling.construction_geometry import relation, aabb, span_vertices
import rigging_engine.construction as rigging


def run_custom_builder(root,script,**craft):
    """Run a reviewed custom builder through sandbox layers 1-2 (authorization still required)."""
    from .sandbox import execute_sandboxed
    path=file(root,script);source=Path(path).read_text(encoding='utf-8')
    with tempfile.TemporaryDirectory(prefix='studio-builder-') as scratch:
        context={'inputs_dir':root,'scratch_dir':scratch,'stage':craft.get('craft_stage'),'objects':craft.get('craft_objects',{}),'materials':craft.get('craft_materials',{}),'collection':craft.get('craft_collection')}
        execute_sandboxed(source,context,extra_globals={'craft_root':PurePath(root),**craft},filename=str(script))


def set_constant(block):
    ad=block.animation_data
    if not ad or not ad.action:return
    action=ad.action
    curves=getattr(action,'fcurves',None)
    if curves is None:
        curves=[]
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:curves.extend(bag.fcurves)
    for fc in curves:
        for p in fc.keyframe_points:p.interpolation='CONSTANT'


def set_uvs(mesh,corner_values,name='FoundationUV'):
    layer=mesh.uv_layers.get(name) or mesh.uv_layers.new(name=name)
    for loop,value in zip(mesh.loops,corner_values):layer.data[loop.index].uv=value
    mesh.uv_layers.active=layer;layer.active_render=True


def blender_rate(fps):
    """Blender stores a rate as integer fps / fps_base (23.976 is 24 / 1.001)."""
    from studio_core.types import parse_fps
    rate=parse_fps(fps).as_fraction()
    if rate.denominator==1:return rate.numerator,1.0
    whole=math.ceil(rate);return whole,float(whole/rate)


def build(root,compiled,stage,host=None,engine='CYCLES'):
    import bpy, visual_asset_engine.modeling.construction_modelkit as mk
    from mathutils import Vector,Euler
    if host:bpy.ops.wm.open_mainfile(filepath=str(file(root,host)),load_ui=False,use_scripts=False)
    else:mk.reset_scene()
    scene=bpy.context.scene;tl=compiled['timeline'];scene.unit_settings.system='METRIC';scene.unit_settings.scale_length=1;scene.render.fps,scene.render.fps_base=blender_rate(tl['fps']);scene.frame_start=tl['start'];scene.frame_end=tl['end']-1;scene.frame_set(tl['start']);source=compiled['source']
    require(bpy.data.collections.get('Craft') is None,'Host already contains Craft collection; use a clean immutable host revision');coll=mk.collection('Craft');lighting=mk.collection('_Craft_Lighting');materials={};images={};objects={};groups={};display={};rigs={};text_specs={};donor_records={};span_records={};stage_index=STAGES.index(stage)
    existing={o.name:o.as_pointer() for o in bpy.data.objects};host_sig={}
    if host:
        import visual_asset_engine.construction.check_geometry as cg
        dg=bpy.context.evaluated_depsgraph_get()
        for o in bpy.context.scene.objects:
            if o.type in cg.GEOM_TYPES:
                m=cg._world_arrays(o,dg);host_sig[o.name]=hashlib.sha256(m['co'].tobytes()+m['lv'].tobytes()+m['lt'].tobytes()).hexdigest()
    def image_for(n):
        name=source['materials'][n]['image']
        if name not in images:images[name]=bpy.data.images.load(str(file(root,name)),check_existing=False)
        return images[name]
    for n,m in source['materials'].items():
        mat=mk.material('mat_'+n,m['color'],roughness=m.get('roughness',.5),metallic=m.get('metallic',0),variation=m.get('variation',0),bump=m.get('bump',0),scale=m.get('scale',8),transmission=m.get('transmission',0),coat=m.get('coat',0),emission=m.get('emission'))
        if 'style' in m:
            from .hero import styled_material;mat=styled_material(bpy,'mat_'+n,m,engine)
        if 'image' in m:
            tex=mat.node_tree.nodes.new('ShaderNodeTexImage');tex.name='Artwork';tex.image=image_for(n);bs=mat.node_tree.nodes.get('Principled BSDF');mat.node_tree.links.new(tex.outputs['Color'],bs.inputs['Base Color'])
        materials[n]=mat
    for c in compiled['components']:
        if STAGES.index(c.get('stage','structure'))>stage_index:continue
        n=c['id'];kind=c['kind'];pos=c.get('position',[0,0,0]);rot=c.get('rotation',[0,0,0]);require(bpy.data.objects.get(n) is None,f'Name conflict {n}')
        if kind=='custom':
            before={o.name:o.as_pointer() for o in bpy.data.objects};run_custom_builder(root,c['script'],craft_objects=objects,craft_materials=materials,craft_collection=coll,craft_stage=stage);after=set(bpy.data.objects.keys());require(set(before)<=after and all(bpy.data.objects[n].as_pointer()==ptr for n,ptr in before.items()),'Custom builder deleted or replaced pre-existing objects');new=after-set(before);geom={v for v in new if bpy.data.objects[v].type in {'MESH','CURVE','SURFACE','FONT','META'}};require(geom==set(c['objects']),f'{n}: custom geometry outputs differ from contract')
            for key in new:
                o=bpy.data.objects[key]
                if key in geom:
                    if coll not in o.users_collection:coll.objects.link(o)
                    groups.setdefault(c['group'],[]).append(key)
                else:require(o.type in ('EMPTY','ARMATURE'),f'Custom undeclared auxiliary {key}')
            objects[n]=[bpy.data.objects[x] for x in c['objects']];continue
        if kind=='fabrication':
            from .fabricated import build as build_fabrication
            o=build_fabrication(root,c,coll,stage);objects[n]=[o];groups.setdefault(c['group'],[]).append(n);continue
        if kind=='donor':
            from visual_asset_engine.modeling.construction_donors import build as build_donor
            imported,record=build_donor(root,c,materials,coll);objects[n]=imported;groups.setdefault(c['group'],[]).extend(o.name for o in imported);donor_records[n]=record;continue
        if kind=='span':
            import visual_asset_engine.construction.check_geometry as cg
            bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();bounds={}
            for a in c['anchors']:
                key=a['component'];coords=[]
                for name in compiled['logical'][key]:
                    m=cg._world_arrays(bpy.data.objects[name],dg);require(len(m['co'])>0,'Span neighbour has no geometry');coords.extend([m['co'].min(0).tolist(),m['co'].max(0).tolist()])
                bounds[key]=aabb(coords)
            vertices,faces,record=span_vertices(bounds,c['anchors'],c['section'],c['embed']);o=mk.mesh_from_data(n,vertices,faces,coll=coll);span_records[n]=record
        elif kind=='box':o=mk.box(n,c['size'],pos,rot,coll)
        elif kind=='sphere':o=mk.sphere(n,c['radius'],pos,rot,coll=coll);o.scale=c.get('scale',[1,1,1])
        elif kind=='cylinder':o=mk.cylinder(n,c['radius'],c['depth'],pos,rot,segments=c.get('segments',48),coll=coll)
        elif kind=='lathe':o=mk.lathe(n,c['profile'],pos,rot,segments=c.get('segments',64),coll=coll)
        elif kind=='profile':o=mk.extrude_profile(n,c['points'],c['depth'],pos,rot,coll=coll)
        elif kind=='tube':o=mk.tube(n,c['points'],c['radius'],location=pos,coll=coll);o.rotation_euler=Euler([math.radians(a) for a in rot])
        elif kind=='mesh':
            edited=compiled.get('edited',{}).get(n);authored=c.get('uvs',c.get('corner_uvs'));per_corner='corner_uvs' in c
            # Authored corner data is in face order, so winding must not be recalculated under it.
            o=mk.mesh_from_data(n,c['vertices'],c['faces'],coll=coll,recalc_normals=edited is None and authored is None);o.location=pos;o.rotation_euler=Euler([math.radians(a) for a in rot])
            if edited is not None:authored=edited['geometry']['uvs']
            if authored is not None:
                require(len(o.data.polygons)==len(c['faces']),f'{n}: Blender rejected faces, so UVs cannot be matched')
                set_uvs(o.data,decl.loop_values(authored,[l.vertex_index for l in o.data.loops],len(o.data.vertices),per_corner=per_corner))
        elif kind=='text':
            data=bpy.data.curves.new(n,'FONT');data.body=c['body'];data.size=c['size'];data.extrude=c.get('depth',0);data.align_x=c.get('align','CENTER');
            if 'font' in c:data.font=bpy.data.fonts.load(str(file(root,c['font'])))
            o=bpy.data.objects.new(n,data);coll.objects.link(o);o.location=pos;o.rotation_euler=Euler([math.radians(a) for a in rot]);text_specs[n]=c['body']
        elif kind=='panel':
            w,h=c['size'];me=bpy.data.meshes.new(n);me.from_pydata([(-w/2,-h/2,0),(w/2,-h/2,0),(w/2,h/2,0),(-w/2,h/2,0)],[],[(0,1,2,3)]);me.update();uv=me.uv_layers.new(name='ArtworkUV')
            for loop,v in zip(uv.data,[(0,0),(1,0),(1,1),(0,1)]):loop.uv=v
            o=bpy.data.objects.new(n,me);coll.objects.link(o);o.location=pos;o.rotation_euler=Euler([math.radians(a) for a in rot]);mat=materials[c['material']].copy();mat.name='panel_'+n;nt=mat.node_tree;bs=nt.nodes.get('Principled BSDF');last=nt.nodes['Artwork'].outputs['Color'];keys=[]
            if stage_index>=STAGES.index('performance'):
                for i,key in enumerate(c.get('states',[])):
                    tex=nt.nodes.new('ShaderNodeTexImage');tex.name=f'State_{i}';tex.image=image_for(key['material']);mix=nt.nodes.new('ShaderNodeMix');mix.data_type='RGBA';mix.name=f'Select_{i}';nt.links.new(last,mix.inputs[6]);nt.links.new(tex.outputs['Color'],mix.inputs[7]);mix.inputs[0].default_value=0
                    if key['frame']>tl['start']:mix.inputs[0].keyframe_insert('default_value',frame=key['frame']-1)
                    mix.inputs[0].default_value=1;mix.inputs[0].keyframe_insert('default_value',frame=key['frame']);last=mix.outputs[2];keys.append(key)
                set_constant(nt)
            nt.links.new(last,bs.inputs['Base Color']);mk.assign(o,mat);display[n]={'base':c['material'],'keys':keys}
        elif kind=='metaball':o=mk.metaball_shell(n,c['balls'],resolution=c.get('resolution',.05),threshold=c.get('threshold',.6),coll=coll);o.location=pos;o.rotation_euler=Euler([math.radians(a) for a in rot])
        elif kind=='curve':o=mk.curve_tube_taper(n,c['points'],c['radii'],bevel_res=c.get('bevel_resolution',6),coll=coll);o.location=pos;o.rotation_euler=Euler([math.radians(a) for a in rot])
        elif kind=='instance':
            proto=objects[c['of']][0];o=proto.copy();o.name=n;coll.objects.link(o);o.location=pos;o.rotation_euler=Euler([math.radians(a) for a in rot]);o.parent=None
        else:raise ValueError('Unsupported component '+kind)
        if c.get('uv_projection'):
            if o.type!='MESH':o=mk.convert_to_mesh(o)
            me=o.data;size=o.scale;set_uvs(me,decl.project_uvs([[v.co[i]*size[i] for i in range(3)] for v in me.vertices],[list(p.vertices) for p in me.polygons],c['uv_projection'],c.get('uv_scale',1)),'ProjectedUV')
        if kind not in ('panel','instance'):mk.assign(o,materials[c['material']])
        if c.get('bevel') and kind not in ('text','panel','instance'):mk.finish(o,bevel=c['bevel'])
        if c.get('smooth'):mk.shade_smooth(o)
        if c.get('modifiers'):decl.apply_modifiers(o,c['modifiers'])
        from .hero import finish_component;finish_component(mk,o,c)
        if c.get('stage_rung'):o['studio_stage_rung']=c['stage_rung']
        if c.get('parent'):
            bpy.context.view_layer.update();mw=o.matrix_world.copy();o.parent=objects[c['parent']][0];o.matrix_world=mw
        objects[n]=[o];groups.setdefault(c['group'],[]).append(o.name)
    for c in compiled['components']:
        for o in objects.get(c['id'],()):
            if c.get('geometry_role'):o['studio_geometry_role']=c['geometry_role']
            if c.get('organic_group'):o['studio_organic_group']=c['organic_group']
    # Composite logical IDs are resolved after expansion. No phantom wall proxies.
    for k,names in compiled['logical'].items():
        if k not in objects and all(bpy.data.objects.get(n) is not None for n in names):objects[k]=[bpy.data.objects[n] for n in names]
    require(objects,'Stage contains no geometry')
    for k,c in rows(source['cameras'],'cameras').items():
        name='cam_'+k;require(bpy.data.objects.get(name) is None,'Camera conflict');cam=bpy.data.objects.new(name,bpy.data.cameras.new(name));lighting.objects.link(cam);cam.location=c['position'];cam.rotation_euler=(Vector(c['target'])-cam.location).to_track_quat('-Z','Y').to_euler();cam.data.type=c['projection'];cam.data.lens=c.get('lens',50);cam.data.ortho_scale=c.get('ortho_scale',5);cam.data.clip_end=10000;scene.camera=cam
    for k,l in rows(source.get('lights',[]),'lights').items():
        name='light_'+k;require(bpy.data.objects.get(name) is None,'Light conflict');data=decl.light(name,l);o=bpy.data.objects.new(name,data);lighting.objects.link(o);o.location=l['position'];o.rotation_euler=(Vector(l['target'])-o.location).to_track_quat('-Z','Y').to_euler()
    if stage_index>=STAGES.index('performance'):
        for r in compiled.get('rigs',source.get('rigs',[])):
            require(r['mesh'] in objects,'Rig mesh not yet built');require(bpy.data.objects.get(r['id']) is None,'Rig object conflict');rigs[r['id']]=rigging.build(r,objects[r['mesh']][0],coll,objects)
    scene.frame_set(tl['start']);bpy.context.view_layer.update()
    if host:
        import visual_asset_engine.construction.check_geometry as cg
        dg=bpy.context.evaluated_depsgraph_get()
        for name,expected in host_sig.items():
            o=bpy.data.objects.get(name);require(o is not None and o.as_pointer()==existing[name],'Host geometry replaced');m=cg._world_arrays(o,dg);require(hashlib.sha256(m['co'].tobytes()+m['lv'].tobytes()+m['lt'].tobytes()).hexdigest()==expected,'Protected host geometry changed: '+name)
    return {'groups':groups,'objects':{k:[o.name for o in v] for k,v in objects.items()},'text':text_specs,'displays':display,'rigs':list(rigs),'host_signature':host_sig,'donors':donor_records,'spans':span_records}


def image_hash(im):
    import bpy
    require(im is not None,'Missing image')
    if im.packed_file:return hashlib.sha256(bytes(im.packed_file.data)).hexdigest()
    return sha(bpy.path.abspath(im.filepath))


def inspect(root,compiled,state,stage,policy,out,tag,requirements=()):
    import bpy, visual_asset_engine.construction.check_geometry as cg, visual_asset_engine.construction.check_channels as check_channels, visual_asset_engine.construction.verify_cuts as verify_cuts
    source=compiled['source'];tl=compiled['timeline'];scene=bpy.context.scene;scene.frame_set(tl['start']);bpy.context.view_layer.update();groups=state['groups'];spec={'units':'m','ground':False,'assembly_groups':groups,'independent_islands':list(policy.get('independent_islands',{})),'contact_tolerance':policy.get('contact_tolerance',.002),'max_verts':policy.get('max_verts',250000),'parts':policy.get('parts',{})}
    spec['parts']={k:v for k,v in spec['parts'].items() if k in {n for members in groups.values() for n in members}}
    if stage!='final':
        spec['parts']={k:{**v,'attached_to':[n for n in v.get('attached_to',[]) if n in {x for members in groups.values() for x in members}]} for k,v in spec['parts'].items()}
    # At final the entire requested spec must resolve.
    if stage=='final':require(set(policy.get('parts',{}))<=set(spec['parts']),'Missing specified final parts')
    rep=cg.run(spec=spec,collection='Craft',verbose=False);errs=list(rep['errors']);receipts={'geometry':rep,'relations':{},'content':{},'rigs':{}};dg=bpy.context.evaluated_depsgraph_get();boxes={}
    for k,names in state['objects'].items():
        coords=[]
        for name in names:
            o=bpy.data.objects.get(name);require(o is not None,'Missing declared object '+name);m=cg._world_arrays(o,dg);require(len(m['co'])>0,'Empty object');coords.extend([m['co'].min(0).tolist(),m['co'].max(0).tolist()])
        boxes[k]=aabb(coords)
    for r in source['relations']:
        if not {r['a'],r['b']}<=set(boxes):
            if stage=='final':errs.append('Missing relation endpoint '+r['id'])
            continue
        ok,data=relation(r,boxes);receipts['relations'][r['id']]={'pass':ok,**data}
        if not ok:errs.append('Failed relation '+r['id'])
    for c in compiled['components']:
        n=c['id']
        if c['kind']=='fabrication' and n in state['objects']:
            from .fabricated import audit as audit_fabrication
            proof=audit_fabrication(root,c,bpy.data.objects[n],stage,tl)
            receipts.setdefault('fabrication',{})[n]=proof
            if 'content' in proof:receipts['content'][n]=proof['content']
    for n,body in state['text'].items():
        o=bpy.data.objects[n];ok=o.type=='FONT' and o.data.body==body and not o.hide_render;receipts['content'][n]={'text':o.data.body,'pass':ok}
        if not ok:errs.append('Exact text differs '+n)
    for n,d in state['displays'].items():
        o=bpy.data.objects[n];mat=o.data.materials[0];nt=mat.node_tree;nodes=nt.nodes;expected=source['materials'];keys=d['keys'];frames=sorted({tl['start'],tl['end']-1,*[k['frame'] for k in keys],*[k['frame']-1 for k in keys if k['frame']>tl['start']],*[a['frame'] for r in requirements if r['component']==n and STAGES.index(r['stage'])<=STAGES.index(stage) for a in r.get('assertions',[]) if a['kind']=='image']});samples=[]
        for f in frames:
            scene.frame_set(f);bpy.context.view_layer.update();chosen=d['base'];active=-1
            for i,k in enumerate(keys):
                if k['frame']<=f:chosen=k['material'];active=i
                if abs(nodes[f'Select_{i}'].inputs[0].default_value-(1 if k['frame']<=f else 0))>1e-6:errs.append(f'Wrong state factor {n} at {f}')
            # Verify the entire authored chain, not merely a node label.
            prev=nodes['Artwork'];valid=True
            for i,key in enumerate(keys):
                mix=nodes[f'Select_{i}'];tex=nodes[f'State_{i}'];valid=valid and mix.data_type=='RGBA' and len(mix.inputs[6].links)==1 and mix.inputs[6].links[0].from_node==prev and len(mix.inputs[7].links)==1 and mix.inputs[7].links[0].from_node==tex;prev=mix
            bs=nodes.get('Principled BSDF');output=next((x for x in nodes if x.type=='OUTPUT_MATERIAL' and x.is_active_output),None);valid=valid and bs is not None and len(bs.inputs['Base Color'].links)==1 and bs.inputs['Base Color'].links[0].from_node==prev and output is not None and len(output.inputs['Surface'].links)==1 and output.inputs['Surface'].links[0].from_node==bs
            im=nodes['Artwork' if active<0 else f'State_{active}'].image;actual=image_hash(im);wanted=sha(file(root,expected[chosen]['image']));ok=valid and actual==wanted and not o.hide_render;samples.append({'frame':f,'material':chosen,'sha256':actual,'pass':ok})
            if not ok:errs.append(f'Wrong image or material chain {n} at {f}')
        receipts['content'][n]={'samples':samples,'pass':all(s['pass'] for s in samples)}
    scene.frame_set(tl['start'])
    for r in compiled.get('rigs',source.get('rigs',[])):
        if r['id'] not in state['rigs']:continue
        data=rigging.audit(r,bpy.data.objects[state['objects'][r['mesh']][0]],bpy.data.objects[r['id']],state['objects']);receipts['rigs'][r['id']]=data;errs.extend(data['errors'])
    if stage=='final':
        if policy.get('print_required'):
            for name,h in rep['objects'].items():
                if not h['closed'] or not h['volume'] or h['volume']<=0 or h['loose_edges'] or h['loose_verts']:errs.append('Print requires closed positive-volume geometry: '+name)
        for key,fn in [('channels',check_channels.run),('verify',verify_cuts.run)]:
            if key in policy:
                data=fn(spec={'units':'m',key:policy[key]},verbose=False);receipts[key]=json.loads(json.dumps(data,default=float,allow_nan=False));errs.extend(data['errors'])
    if stage=='final':
        from .hero import verify as verify_hero
        data=verify_hero(verify_cuts.run,state,bpy.data.objects)
        if data is not None:receipts['hero']=json.loads(json.dumps(data,default=float,allow_nan=False));errs.extend(data['errors'])
    receipts['donors']={};receipts['spans']={}
    if compiled.get('edited'):
        receipts['edited']={}
        for n,result in compiled['edited'].items():
            if n not in state['objects']:continue
            o=bpy.data.objects[state['objects'][n][0]];g=result['geometry'];m=o.data
            ok=len(m.vertices)==len(g['vertices']) and all(math.dist(v.co,p)<=1e-5 for v,p in zip(m.vertices,g['vertices'])) and [list(p.vertices) for p in m.polygons]==g['faces']
            if g['uvs'] is not None:
                ok=ok and m.uv_layers.active is not None and all(math.dist(m.uv_layers.active.data[l.index].uv,uv)<=1e-5 for l,uv in zip(m.loops,decl.loop_values(g['uvs'],[x.vertex_index for x in m.loops],len(m.vertices))))
            receipts['edited'][n]={'evidence':result['evidence'],'pass':bool(ok)}
            if not ok:errs.append('Native edited foundation geometry or UVs differ '+n)
    from visual_asset_engine.modeling.construction_donors import audit as audit_donor
    comps=rows(source['components'],'components')
    for n,record in state.get('donors',{}).items():
        proof=audit_donor(comps[n],record,boxes[n],[bpy.data.objects[v] for v in state['objects'][n]],root);receipts['donors'][n]=proof
        if not proof['pass']:errs.append('Donor fit/material association failed '+n)
        if proof.get('native') and proof['pass']:
            for rid,rig_proof in proof['rig_proofs'].items():
                require(rid not in receipts['rigs'],'Duplicate native deformation proof')
                receipts['rigs'][rid]=rig_proof
    pairs={frozenset(x) for x in rep.get('contact_pairs',[])}
    for n,record in state.get('spans',{}).items():
        from visual_asset_engine.modeling.construction_geometry import span_vertices
        c=comps[n];v,_,recomputed=span_vertices(boxes,c['anchors'],c['section'],c['embed']);expected=aabb(v);actual=boxes[n];tol=policy['contact_tolerance'];ok=all(abs(x-y)<=tol for a,b in zip(expected,actual) for x,y in zip(a,b)) and all(abs(x-y)<=tol for a,b in zip(record['endpoints'],recomputed['endpoints']) for x,y in zip(a,b));contacts={a['component']:any(frozenset((n,x)) in pairs for x in state['objects'][a['component']]) for a in c['anchors']};ok=ok and all(contacts.values());receipts['spans'][n]={**recomputed,'contacts':contacts,'pass':ok}
        if not ok:errs.append('Measured member has wrong fit or missing neighbour contact '+n)
    from production_engine.time_contracts import dialogue_evidence
    receipts['dialogue']=dialogue_evidence(tl,root)
    receipts['motion']={}
    for r in requirements:
        if STAGES.index(r['stage'])>STAGES.index(stage):continue
        for a in r.get('assertions',[]):
            if a['kind']!='motion':continue
            base=None;maximum=0.;names=state['objects'][r['component']]
            for f in a['frames']:
                scene.frame_set(f);bpy.context.view_layer.update();dg=bpy.context.evaluated_depsgraph_get();samples=[cg._world_arrays(bpy.data.objects[n],dg) for n in names]
                current=[(m['co'],m['edges'],m['lv']) for m in samples]
                if base is None:base=current
                else:
                    import numpy as np
                    for (p,e,l),(q,g,h) in zip(base,current):
                        require(p.shape==q.shape and np.array_equal(e,g) and np.array_equal(l,h),'Motion audit requires stable topology')
                        require(np.isfinite(q).all(),'Nonfinite motion coordinates');maximum=max(maximum,float(np.linalg.norm(q-p,axis=1).max()))
            receipts['motion'].setdefault(r['component'],[]).append({'frames':a['frames'],'max_displacement':maximum})
    scene.frame_set(tl['start']);bpy.context.view_layer.update();receipts['boxes']=boxes
    from visual_asset_engine.construction.assertions import check as check_assertion
    for r in requirements:
        if r['mandatory'] and STAGES.index(r['stage'])<=STAGES.index(stage):
            for a in r.get('assertions',[]):
                if not check_assertion(a,r['component'],receipts):errs.append('Required assertion failed '+r['id'])
    receipts['errors']=errs;receipts['summary']={'errors':len(errs),'warnings':rep['summary']['warnings']};write(out/(tag+'.json'),receipts);return receipts


def views(compiled,out):
    import bpy
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector
    scene=bpy.context.scene;r=scene.render;old=(scene.camera,scene.frame_current,r.resolution_x,r.resolution_y,r.resolution_percentage,r.filepath,r.image_settings.file_format);report={}
    try:
        for k,c in rows(compiled['source']['cameras'],'cameras').items():
            camera=bpy.data.objects['cam_'+k];scene.camera=camera;scene.frame_set(c.get('frame',compiled['timeline']['start']));w,h=c['size'];r.resolution_x=w;r.resolution_y=h;r.resolution_percentage=100;r.image_settings.file_format='PNG';name='view_'+k+'.png';r.filepath=str(out/name);bpy.ops.render.render(write_still=True);require((out/name).is_file(),'Missing camera render');landmarks=[]
            for l in c.get('landmarks',[]):
                uv=world_to_camera_view(scene,camera,Vector(l['world']));p=[uv.x*w,(1-uv.y)*h];err=math.dist(p,l['pixel']);landmarks.append({'id':l['id'],'projected_px':p,'error_px':err,'within_tolerance':uv.z>0 and err<=l['tolerance_px']})
            report[k]={'file':name,'frame':scene.frame_current,'size':[w,h],'projection':camera.data.type,'matrix':[list(v) for v in camera.matrix_world],'source':c.get('source'),'landmarks':landmarks}
    finally:
        scene.camera,f,r.resolution_x,r.resolution_y,r.resolution_percentage,r.filepath,r.image_settings.file_format=old;scene.frame_set(f)
    write(out/'views.json',report);return report


def render_sequence(compiled,out,policy):
    import bpy
    from production_engine.time_contracts import camera_at
    scene=bpy.context.scene;r=scene.render;clock=compiled['timeline'];cameras=rows(compiled['source']['cameras'],'cameras');folder=out/'frames';folder.mkdir();old=(scene.camera,scene.frame_current,r.resolution_x,r.resolution_y,r.resolution_percentage,r.filepath);frames=[]
    try:
        r.resolution_x,r.resolution_y=policy['size'];r.resolution_percentage=100
        for f in range(clock['start'],clock['end']):
            key=camera_at(clock,cameras,f);scene.camera=bpy.data.objects['cam_'+key];scene.frame_set(f);name=f'frames/frame_{f:06d}.png';r.filepath=str(out/name);bpy.ops.render.render(write_still=True);frames.append({'frame':f,'camera':key,'file':name,'sha256':sha(file(out,name))})
    finally:
        scene.camera,f,r.resolution_x,r.resolution_y,r.resolution_percentage,r.filepath=old;scene.frame_set(f)
    result={'start':clock['start'],'end':clock['end'],'fps':clock['fps'],'frames':frames};write(out/'sequence.json',result);return result


def execute(root,out,stage):
    import bpy, visual_asset_engine.construction.render_views as render_views
    from blender_runtime import require_version
    require_version(bpy.app.version)
    root=Path(root).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True);project=read(root/'specification.json');c=compile_recipe(root,read(file(root,project['scene'])));state=build(root,c,stage,project.get('host'),engine=project['render']['engine']);scene=bpy.context.scene
    tag_components(state)
    try:scene.render.engine=project['render']['engine']
    except ValueError:
        if project['render']['engine']!='BLENDER_EEVEE':raise
        scene.render.engine='BLENDER_EEVEE_NEXT'
    scene.render.image_settings.file_format='PNG';scene.render.film_transparent=False
    if scene.render.engine=='CYCLES':scene.cycles.samples=project['render']['samples']
    before=inspect(root,c,state,stage,{**project['geometry'],'print_required':project['purpose']=='print'},out,'geometry',project['requirements']);require(not before['errors'],'Mechanical gate failed; inspect geometry.json')
    # Save a fresh native candidate with assets packed, then inspect the reopened bytes.
    bpy.ops.file.pack_all();model=out/'model.blend';require(not model.exists(),'Candidate already exists');bpy.ops.wm.save_as_mainfile(filepath=str(model),compress=False);bpy.ops.wm.open_mainfile(filepath=str(model),load_ui=False,use_scripts=False);verify_component_tags(state);after=inspect(root,c,state,stage,{**project['geometry'],'print_required':project['purpose']=='print'},out,'reopened',project['requirements']);require(not after['errors'] and before['geometry']['geometry_sha256']==after['geometry']['geometry_sha256'] and before['content']==after['content'] and before['rigs']==after['rigs'] and before['motion']==after['motion'] and before['relations']==after['relations'] and before['boxes']==after['boxes'] and before.get('edited')==after.get('edited') and before.get('fabrication')==after.get('fabrication') and before['donors']==after['donors'] and before['spans']==after['spans'] and before['dialogue']==after['dialogue'] and before.get('channels')==after.get('channels') and before.get('verify')==after.get('verify') and before.get('hero')==after.get('hero'),'Saved candidate differs or failed reopening')
    render_views.run(str(out),mode='clay',res=project['render']['diagnostic_resolution'],collection='Craft')
    if STAGES.index(stage)>=STAGES.index('surface'):render_views.run(str(out),mode='shaded',res=project['render']['diagnostic_resolution'],collection='Craft')
    report=views(c,out);require(all(l['within_tolerance'] for v in report.values() for l in v['landmarks']),'Declared camera landmarks fail tolerance')
    if stage=='final' and project.get('export_glb'):
        bpy.ops.wm.open_mainfile(filepath=str(model),load_ui=False,use_scripts=False)
        result=bpy.ops.export_scene.gltf(filepath=str(out/'model.glb'),export_format='GLB');require('FINISHED' in result,'GLB export failed')
    sequence=render_sequence(c,out,project['render']) if stage=='final' and project['render'].get('sequence') else None
    write(out/'native_receipt.json',{'sequence':sequence,'stage':stage,'blender':bpy.app.version_string,'runtime':list(bpy.app.version),'coordinate_space':'metre','scene_sha256':canonical(c['source']),'geometry_sha256':after['geometry']['geometry_sha256'],'state':state,'views':report,'export_glb':stage=='final' and project.get('export_glb',False)})



def tag_components(state):
    import bpy
    # Every emitted geometry name is a stable part ID. Logical composite aliases remain in state.objects.
    donor_aux={n for row in state.get('donors',{}).values() if row.get('native') for n in [*row['auxiliaries'],row['anchor']]}
    ids=sorted({n for group in state['objects'].values() for n in group}|set(state['rigs'])|donor_aux)
    for name in ids:
        ident(name);ob=bpy.data.objects[name];require(ob.get('studio_component_id') in (None,name),'Conflicting stable component identity');ob['studio_component_id']=name
    state['component_ids']={name:name for name in ids}
    verify_component_tags(state)


def verify_component_tags(state):
    import bpy
    for key,name in state['component_ids'].items():
        require(bpy.data.objects.get(name) is not None and bpy.data.objects[name].get('studio_component_id')==key,'Missing or changed component identity: '+key)
