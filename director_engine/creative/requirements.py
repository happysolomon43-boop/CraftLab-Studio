"""Required scene features: immutable registry revision and canonical placement binding."""
from pathlib import Path
from reference_engine.common import ROOT, digest, read
from studio_core.types import fields, ident, text, integer, need, token


def revision(kind, asset):
    ident(asset)
    if kind == 'prop':
        from physics_engine.assets import get, LIB
        if (LIB / asset).is_dir():
            directory, manifest = get(asset)
            caps=[]
            if manifest.get('schema')==3:
                from visual_asset_engine.construction.publication import verify_directory,capabilities
                _,receipt=verify_directory(directory,asset,'prop')
                return {'revision':digest(directory/'manifest.json'),'files':manifest['files'],'capabilities':capabilities(receipt)}
            if 'sculpt_assembly_evidence.json' in manifest['files']:caps=['custom_sculpted_geometry','topology_preserving_deformation','articulated_prop']
            if 'sculpt_evidence.json' in manifest['files']:caps=['custom_sculpted_geometry','topology_preserving_deformation']
            if 'native_evidence.json' in manifest['files']:
                e=read(directory/'native_evidence.json');caps=['custom_sculpted_geometry', 'topology_preserving_deformation' if e['topology_preserved'] else 'topology_changing_sculpt']
            metadata={}
            if 'fabrication_evidence.json' in manifest['files']:
                from fabrication_engine.publication import capabilities
                evidence=read(directory/'fabrication_evidence.json')
                caps.extend(capabilities(evidence,manifest))
                direction=evidence.get('assembly_contract',{}).get('art_direction_sha256')
                if direction:metadata['fabrication_art_direction_sha256']=direction
            return {'revision': digest(directory/'manifest.json'), 'files': manifest['files'], 'capabilities': caps, **metadata}
        from bounce.core.propinfo import PROPS
        need(asset in PROPS, 'unknown prop '+asset)
        return {'revision': token([PROPS[asset],digest(ROOT/'bounce/core/propinfo.py'),digest(ROOT/'bounce/render/proplib.py')]),'files':{},'capabilities':[]}
    if kind == 'articulated_rig':
        from rigging_engine.native_armature import get
        d,m,doc=get(asset)
        caps=doc['capabilities'] if m.get('schema')==3 else ['bone_articulation']
        if 'sculpt_rig.json' in m['files']:caps.extend(['custom_sculpted_geometry','topology_preserving_deformation','deforming_sculpt'])
        if 'rebind_receipt.json' in m['files']:
            from rigging_engine.native_armature import verify_rebind_receipt
            row=verify_rebind_receipt(read(d/'rebind_receipt.json'),d/'model.blend',doc,m['collection'],m['armature'])
            if row.get('parts'):caps.append('native_reconstructed_rig')
            if 'cache' in row:caps.extend(['native_wardrobe_cache','native_cloth_bake' if row['cache']['mode']=='cloth' else 'native_corrective_bake'])
        return {'revision':digest(d/'manifest.json'),'files':m['files'],'capabilities':caps}
    if kind == 'character':
        from character_engine.library import validate_asset
        validate_asset(asset)
        d=ROOT/'assets/avatars_classic'/asset
        need((d/'avatar.json').is_file(),'missing character geometry')
        files={str(p.relative_to(d)):digest(p) for p in sorted(d.rglob('*')) if p.is_file()}
        from character_engine.atelier import binding
        b=binding(asset)
        if b is not None:
            files.update({'atelier:'+k:v for k,v in b['files'].items()})
            return {'revision':token(files),'files':files,'capabilities':['calibrated_atelier_foundation'],'atelier':{'starter':b['starter'],'files':b['files'],**({'foundation_edits':b['foundation_edits']} if 'foundation_edits' in b else {}),**({'starter_fits':b['starter_fits']} if 'starter_fits' in b else {})}}
        return {'revision':token(files),'files':files,'capabilities':[]}
    if kind == 'set':
        d=ROOT/'bounce/render/setlib'
        paths=[d/(asset+x) for x in ('.json','.py')]
        from bounce.core import setinfo
        need(asset in setinfo.SETS,'unknown set '+asset)
        files={str(p.relative_to(ROOT)):digest(p) for p in paths if p.is_file()}
        if not files:
            files={str(p.relative_to(ROOT)):digest(p) for p in (ROOT/'bounce/render/sets.py', ROOT/'bounce/render/sets_school.py', ROOT/'bounce/core/setinfo.py') if p.is_file()}
        caps=[]
        # Include managed geometry embedded in published sets.
        if paths[0].is_file():
            meta=read(paths[0])
            if 'native_collection' in meta:
                from visual_asset_engine.construction.publication import native_metadata
                native=native_metadata('set',asset);need(native is not None,'Missing native set collection');nd,nm,nr=native
                need(meta['native_collection']==digest(nd/'manifest.json'),'Native set collection revision changed')
                need(meta.get('reference_geometry')==[{'kind':'library','prop':asset,'pos':[0,0,0]}],'Native set placement changed')
                files['native:'+asset]=meta['native_collection'];return {'revision':token(files),'files':files,'capabilities':nr['capabilities']}
            if 'architecture' in meta:
                from world_engine.legacy_studs import validate
                need(meta['architecture']['recipe']['name']==asset,'Architectural set identity mismatch')
                e=validate(meta,meta['reference_geometry'])
                caps=['authored_architecture']
                if e['openings']:caps.append('structural_openings')
                if e.get('forms'):caps.append('measured_architectural_forms')
                if any(f.get('reconstruction') for f in e.get('forms',[])):caps.append('calibrated_architectural_reconstruction')
                for prop in e['dependencies']:files['prop:'+prop]=revision('prop',prop)['revision']
                if e.get('dressing'):caps.append('constraint_dressed_environment')
                if any('mapped_graphic_surface' in a.get('required_capabilities',[]) and 'wall_mount' in a for a in meta['architecture']['recipe'].get('assets',[])+[x['placement'] for x in e.get('dressing',{}).get('decisions',[]) if 'placement' in x]):caps.append('architectural_graphic_mounts')
            for row in meta.get('reference_geometry',[]):
                if row['kind']=='library':files['prop:'+row['prop']]=revision('prop',row['prop'])['revision']
        return {'revision':token(files),'files':files,'capabilities':caps}
    raise ValueError('Unsupported feature kind: '+str(kind))


def bind(requirements, plan, clock, catalog=None):
    from studio_core.types import parse_fps
    result=[];seen=set();fps=clock['fps'];fps_f=parse_fps(fps).to_float()
    for r in requirements:
        fields(r,('id','description','status'),('asset_kind','asset_id','instance','start_frame','end_frame','revision','capabilities','content'),label='requirement')
        rid=ident(r['id']);need(rid not in seen,'duplicate requirement '+rid);seen.add(rid);text(r['description']);need(r['status']=='resolved','unresolved authoring requirement: '+r['description'])
        kind=r.get('asset_kind');asset=r.get('asset_id');need(kind in ('prop','character','set','effect','articulated_rig') and isinstance(asset,str),'resolved requirement must bind an installed asset kind/id')
        if catalog is not None and kind!='effect':need(any(x['kind']==kind and x['id']==asset for x in catalog),'resolved requirement must bind an installed asset')
        typed=set(r)&{'instance','start_frame','end_frame','revision','capabilities','content'}
        if not typed:
            # Old projects retain the original membership contract; never claim placement proof.
            need(kind!='effect','timed effects require an instance and revision binding')
            continue
        need({'instance','start_frame','end_frame','revision','capabilities'}<=set(r),'incomplete requirement binding: '+rid)
        instance=ident(r['instance']);a=integer(r['start_frame'],0,clock['total_frames']-1,'requirement start');z=integer(r['end_frame'],a+1,clock['total_frames'],'requirement end')
        if kind=='effect':
            from physics_engine.raincloud import revision as effect_revision
            need(asset=='raincloud','unknown timed effect kind')
            matches=[e['raincloud'] for b in plan['beats'] for e in b.get('physics',{}).get('effects',[]) if e.get('kind')=='raincloud' and e['raincloud']['id']==instance]
            need(matches and all(x==matches[0] for x in matches),'missing or inconsistent timed effect instance: '+rid)
            actual={'revision':effect_revision(matches[0]),'files':{},'capabilities':['world_space_effect'] if matches[0]['anchor']['space']=='world' else ['actor_anchored_effect']}
        else:actual=revision(kind,asset)
        need(r['revision']==actual['revision'],'asset revision mismatch: '+rid)
        caps=r['capabilities'];need(isinstance(caps,list) and all(isinstance(c,str) for c in caps) and set(caps)<=set(actual['capabilities']),'required capability lacks geometry evidence: '+rid)
        spans=[]
        for i,(beat,seg) in enumerate(zip(plan['beats'],clock['segments'])):
            lo=max(a,seg['start_frame']);hi=min(z,seg['end_frame'])
            if lo>=hi:continue
            if kind=='prop':
                rows=[p for p in beat.get('props',[]) if p.get('name')==instance and p.get('prop')==asset]
                need(len(rows)==1,'incorrect or missing prop instance: '+rid)
                p=rows[0];need(p.get('show',0)*fps_f<=lo-seg['start_frame']+1e-8 and p.get('hide',float('inf'))*fps_f>=hi-seg['start_frame']-1e-8,'required prop hidden during requested frames: '+rid)
                if set(caps)&{'dynamic_display','functional_visual_state'}:
                    from fabrication_engine.displays import validate_tracks
                    need('display_tracks' in p,'Required display has no canonical state schedule: '+rid)
                    validate_tracks(asset,p['display_tracks'],clock['total_frames'])
                placement=p
            elif kind=='character':
                need(instance not in beat.get('articulated',{}),'Manual articulated override cannot satisfy a pinned character identity: '+rid)
                variant=beat.get('outfit_assets',{}).get(instance,plan['cast'].get(instance))
                if instance in beat.get('wardrobe',{}):variant=plan.get('characters',{}).get(instance,{}).get('wardrobe',{}).get(beat['wardrobe'][instance])
                need(variant==asset and instance in beat['place'],'incorrect or missing character instance: '+rid);placement=beat['place'][instance]
            elif kind=='articulated_rig':
                placement=beat.get('articulated',{}).get(instance)
                need(instance in beat['place'] and isinstance(placement,dict) and placement.get('asset')==asset and 'starter' not in placement,'incorrect or missing articulated instance: '+rid)
            elif kind=='effect':
                rows=[e for e in beat.get('physics',{}).get('effects',[]) if e.get('kind')=='raincloud' and e['raincloud']['id']==instance]
                need(len(rows)==1,'incorrect or missing effect instance: '+rid);e=rows[0]
                need(e['raincloud']['start_frame']<=lo and e['raincloud']['end_frame']>=hi,'effect does not cover required frame interval: '+rid)
                placement=e
            else:
                need(instance==asset and beat['set']==asset,'incorrect or missing set instance: '+rid);placement=beat['set']
            if 'native_collection' in actual['capabilities']:
                from visual_asset_engine.construction.publication import native_metadata,beat_mapping
                nd,nm,nr=native_metadata(kind,asset);beat_mapping(nr['timing'],seg['start_frame'],seg['end_frame']-seg['start_frame'],fps)
            span={'beat':i,'start_frame':lo,'end_frame':hi,'placement':placement}
            if 'content' in r:
                from fabrication_engine.content import bind as bind_content
                span['content']=bind_content(kind,asset,instance,placement,r['content'],lo,hi)
                span['content_assertions']=r['content']
                span['segment_start_frame']=seg['start_frame']
            spans.append(span)
        need(sum(s['end_frame']-s['start_frame'] for s in spans)==z-a,'incomplete clock coverage: '+rid)
        result.append({'id':rid,'kind':kind,'asset_id':asset,'instance':instance,'start_frame':a,'end_frame':z,'dependency':actual,'spans':spans,'state':'plan_bound','picture_review_required':True})
    return result


def verify_bake(bindings, first, fps, set_name, actors, props, frames, physics_report, articulated=None):
    """Confirm that compiled bindings really survived the native scene builder."""
    import copy
    from studio_core.types import parse_fps
    fps_f=parse_fps(fps).to_float()
    bindings=copy.deepcopy(bindings);articulated=articulated or {}
    for r in bindings:
        kind=r['kind'];name=r['instance'];asset=r['asset_id'];dep=r['dependency'];spans=r['spans']
        if kind!='effect':need(revision(kind,asset)==dep,'native dependency changed: '+r['id'])
        for span in spans:
            a,z=span['start_frame']-first,span['end_frame']-first
            need(0<=a<z<=len(frames),'native feature span outside bake')
            span['local_start_frame']=a;span['local_end_frame']=z
            if 'content' in span:
                need(first==span['segment_start_frame'],'Required content segment clock changed')
                from fabrication_engine.content import bind as bind_content
                need(bind_content(kind,asset,name,span['placement'],span['content_assertions'],span['start_frame'],span['end_frame'])==span['content'],'Required surface dependency changed during bake')
            if kind=='prop':
                matches=[p for p in props if p.get('name')==name and p.get('prop')==asset];need(len(matches)==1,'required instance lost during bake: '+name)
                if set(dep['capabilities'])&{'dynamic_display','functional_visual_state'} and 'display_tracks' in span['placement']:
                    from fabrication_engine.displays import slice_tracks
                    need(matches[0].get('display_timeline')==slice_tracks(matches[0],span['placement']['display_tracks'],first,first+len(frames)),'Display schedule lost during bake')
                keys=matches[0].get('vis') or [[0,True]]
                need(all(next((bool(v) for t,v in reversed(keys) if t<=i/fps_f+1e-8),True) for i in range(a,z)),'required prop hidden in native bake: '+name)
            elif kind=='articulated_rig':
                spec=articulated.get(name,{})
                need(spec.get('asset')==asset and spec.get('files')==dep['files'] and all(frames[i]['actors'][name].get('vis') for i in range(a,z)),'required articulated mesh absent or hidden: '+name)
            elif kind=='character':
                if 'atelier' in dep:
                    spec=articulated.get(name,{})
                    need(spec.get('atelier_avatar')==asset and spec.get('starter')==dep['atelier']['starter'] and spec.get('files')==dep['atelier']['files'],'Pinned Atelier identity or foundation lost during bake: '+name)
                else:need(name not in articulated,'Classic proxy replaced by articulated mesh: '+name)
                need(actors.get(name)==asset and all(frames[i]['actors'][name].get('vis') for i in range(a,z)),'required character absent or hidden: '+name)
            elif kind=='set':need(set_name==asset,'required set absent')
            else:
                matches=[e for e in physics_report.get('rainclouds',[]) if e['id']==name]
                need(len(matches)==1 and matches[0]['revision']==dep['revision'] and all(matches[0]['states'][i] is not None for i in range(a,z)),'required effect absent from native bake: '+name)
    return bindings


def verify_render(bake, report):
    from fabrication_engine.displays import verify_render as verify_displays
    verify_displays(bake,report)
    from fabrication_engine.interaction import verify_render as verify_interactions
    verify_interactions(bake,report)
    from fabrication_engine.mechanisms import verify_render as verify_mechanisms
    verify_mechanisms(bake,report)
    from physics_engine.native_relations import verify_render as verify_relations
    verify_relations(bake,report)
    required=bake.get('requirement_bindings',[])
    if not required:return
    from fabrication_engine.content import verify_receipts as verify_content
    verify_content(required,report,len(bake['frames']))
    loaded=report.get('required_features_loaded',[])
    expected=[{'id':r['id'],'kind':r['kind'],'instance':r['instance'],'asset_id':r['asset_id'],'revision':r['dependency']['revision']} for r in required]
    need(loaded==expected,'Blender loaded-feature evidence does not match native bake')
    for row in required:
        atelier=row['dependency'].get('atelier')
        if atelier is not None:
            loaded=report.get('starter_rigs',{}).get(row['instance'],{})
            need(loaded.get('atelier_avatar')==row['asset_id'] and loaded.get('rig')==atelier['starter'] and loaded.get('files')==atelier['files'] and loaded.get('visible_meshes',0)>0 and loaded.get('frames')==len(bake['frames']),'Missing evaluated Atelier identity load evidence')
            if 'foundation_edits' in atelier:
                from rigging_engine.foundation_native import verify_receipts
                verify_receipts(atelier['foundation_edits'],loaded.get('foundation_sculpt'))
            if 'starter_fits' in atelier:
                from rigging_engine.foundation_native import verify_garment_receipts
                verify_garment_receipts(atelier['starter_fits'],loaded.get('starter_surface_fits'))
        if 'rebind_receipt.json' in row['dependency'].get('files',{}):
            entry=report.get('articulated_loaded',{}).get(row['instance'],{});measured=entry.get('measured',{});need(entry.get('asset_id')==row['asset_id'] and entry.get('revision')==row['dependency']['revision'] and entry.get('files')==row['dependency']['files'] and measured.get('rebind_receipt_sha256')==row['dependency']['files']['rebind_receipt.json'],'Missing actual reconstructed rig adoption evidence')
            if 'native_wardrobe_cache' in row['dependency']['capabilities']:
                from rigging_engine.native_armature import get,verify_rebind_receipt
                d,m,doc=get(row['asset_id']);cache=verify_rebind_receipt(read(d/'rebind_receipt.json'),d/'model.blend',doc,m['collection'],m['armature'])['cache'];actual=measured.get('wardrobe_cache',{});need(actual.get('frames')==len(bake['frames']) and actual.get('mode')==cache['mode'] and actual.get('local_geometry_sha256')==token(cache['local_geometry_sha256']),'Missing actual native wardrobe replay evidence')
                import math
                minimum=actual.get('minimum_sampled_normal_clearance');scale=bake.get('articulated',{}).get(row['instance'],{}).get('scale',1.);need(type(scale) in (int,float) and math.isfinite(scale) and scale>0 and type(minimum) in (int,float) and math.isfinite(minimum) and minimum>=cache['clearance']*scale-1e-5*max(1.,scale),'Missing verified adopted garment clearance')
        if 'native_collection' in row['dependency']['capabilities']:
            from visual_asset_engine.construction.publication import native_metadata
            d,m,r=native_metadata(row['kind'],row['asset_id']);instance=row['instance'];rows=[x for x in report.get('native_collections_loaded',[]) if x['asset_id']==row['asset_id'] and x['instance']==instance]
            need(len(rows)==1 and rows[0]['receipt_sha256']==m['files']['native_receipt.json'] and rows[0]['revision']==digest(d/'manifest.json') and rows[0]['evaluated_frames']==(len(bake['frames']) if r['timing']['animated'] else 1),'Missing evaluated native collection load evidence')
        if row['kind']=='set' and 'authored_architecture' in row['dependency']['capabilities']:
            from world_engine.legacy_studs import expected_receipt
            meta=read(ROOT/'bounce/render/setlib'/(row['asset_id']+'.json'))
            need(report.get('architecture_loaded')==expected_receipt(meta),'Incomplete architectural component load receipt')
