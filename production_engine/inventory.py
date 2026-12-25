"""Discover installed native and managed assets without mutating their source files."""
from reference_engine.common import ROOT,read
from reference_engine.runtime import town


def catalog(query=''):
    from character_engine.library import validate_asset
    from physics_engine.assets import get,LIB as prop_library
    base=ROOT/'assets/avatars_classic'; rows=[]
    for p in sorted(base.iterdir()):
        if not (p/'avatar.json').is_file(): continue
        try:
            m=validate_asset(p.name)
            info=read(p/'avatar.json').get('atelier') if m else None
            hand_anchors=[];foot_anchors=[];secondary_parts=[]
            if info and info['foundation']!='native':
                from character_engine.atelier import binding
                binding(p.name)
                from rigging_engine.anatomy import get as get_anatomy
                review,_=get_anatomy(info['foundation']);hand_anchors=sorted(review.get('grips',{}));foot_anchors=sorted(review.get('feet',{}));secondary_parts=sorted(review.get('secondary_parts',[]))
            rows.append({'kind':'character','id':p.name,'managed':bool(m),**({'identity':m['identity'],'version':m['version'],'description':m.get('description','')} if m else {}),**({'atelier':{'foundation':info['foundation'],'needs':info['needs'],'reviewed_hand_anchors':hand_anchors,'reviewed_foot_anchors':foot_anchors,'reviewed_secondary_parts':secondary_parts,'portrait':bool(info['portrait']),'portrait_faces':list(info['portrait'].get('artwork',{})) if info['portrait'] and info['portrait'].get('schema')=='portrait-composition/v2' else [],'portrait_capabilities':{k:v['capabilities'] for k,v in info['portrait']['artwork'].items()} if info['portrait'] and info['portrait'].get('schema')=='portrait-composition/v2' else {},'private_only':info['private_only']}} if info else {})})
        except (ValueError,OSError,KeyError) as e: rows.append({'kind':'invalid_asset','id':p.name,'error':str(e)})
    native=town()
    from fabrication_engine.content import SYMBOLIC_CARRIERS
    for name,meta in native.propinfo.PROPS.items():
        if name not in SYMBOLIC_CARRIERS:rows.append({'kind':'prop','id':name,'metadata':meta})
    for name,meta in native.setinfo.SETS.items():
        row={'kind':'set','id':name,'description':str(meta.get('use','')) if isinstance(meta,dict) else ''}
        if isinstance(meta,dict) and 'native_collection' in meta:
            try:
                from visual_asset_engine.construction.publication import native_metadata
                _,_,r=native_metadata('set',name);row['native_collection']={'capabilities':r['capabilities'],'components':r['components'],'timing':r['timing'],'content':r['source_content']}
            except (ValueError,OSError,KeyError,TypeError) as e:row={'kind':'invalid_asset','id':name,'error':str(e)}
        if isinstance(meta,dict) and 'architecture' in meta:
            try:
                from world_engine.architecture import inspect
                e=inspect(name)['evidence'];row['architecture']={k:e[k] for k in ('zones','openings','mounts','dependencies','object_count')};row['architecture'].update({k:e[k] for k in ('forms','dressing') if k in e});row['description']+=' · authored architecture'
            except (ValueError,OSError,KeyError,TypeError) as e:row={'kind':'invalid_asset','id':name,'error':str(e)}
        rows.append(row)
    for p in sorted(prop_library.iterdir()) if prop_library.is_dir() else []:
        if p.is_dir() and not p.name.startswith('.'):
            try:
                d,m=get(p.name)
                if m.get('schema')==3 and m['native_kind']=='set':continue
                row={'kind':'prop','id':p.name,'metadata':m,'description':m['category']+' (managed geometry)'}
                if m.get('schema')==3:
                    r=read(d/'native_receipt.json');row['native_collection']={'capabilities':r['capabilities'],'components':r['components'],'timing':r['timing'],'content':r['source_content']}
                if 'fabrication_evidence.json' in m['files']:
                    e=read(d/'fabrication_evidence.json');row['fabrication']={'surfaces':e['surfaces'],'content_sha256':e['content_sha256'],'displays':e.get('displays',{}),'streams':{k:{'size':v['size'],'frames':len(v['states'])} for k,v in e.get('streams',{}).items()},'photographs':e.get('photographs',{}),'text':[l['text'] for a in e['artworks'].values() for l in a['layers'] if l['kind']=='text'],'artworks':{k:{'pixel_sha256':a['pixel_sha256'],'layers':[l for l in a['layers'] if l['kind'] in ('text','image')]} for k,a in e['artworks'].items()}};row['description']+=' · authored graphic surfaces'
                    if e.get('functional_tracks'):row['fabrication']['functional_tracks']=e['functional_tracks']
                    if e.get('assembly_contract'):row['fabrication']['assembly_contract']=e['assembly_contract']
                rows.append(row)
            except (ValueError,OSError,KeyError) as e: rows.append({'kind':'invalid_asset','id':p.name,'error':str(e)})
    from fabrication_engine import photography
    if photography.LIB.is_dir():
        for p in sorted(photography.LIB.iterdir()):
            if p.is_dir() and not p.name.startswith('.'):
                try:rows.append({'kind':'photograph','id':p.name,**photography.inspect(p.name)})
                except (ValueError,OSError,KeyError) as e:rows.append({'kind':'invalid_asset','id':p.name,'error':str(e)})
    from visual_asset_engine import images
    if images.LIB.exists():
        for p in sorted(images.LIB.iterdir()):
            if p.is_dir() and (p/'manifest.json').is_file():
                try:
                    _,m=images.get(p.name);rows.append({'kind':'visual_reference','id':p.name,'description':m.get('description',''),'views':[i['view'] for i in m['images']]})
                except (ValueError,OSError,KeyError) as e:rows.append({'kind':'invalid_asset','id':p.name,'error':str(e)})
    from rigging_engine.native_armature import LIB as riglib,get as get_rig
    if riglib.exists():
        for p in sorted(riglib.iterdir()):
            if p.is_dir() and (p/'manifest.json').is_file():
                try:
                    _,m,doc=get_rig(p.name);rows.append({'kind':'articulated_rig','id':p.name,'metadata':m,**({'native_collection':{'capabilities':doc['capabilities'],'components':doc['components'],'timing':doc['timing'],'content':doc['source_content']}} if m.get('schema')==3 else {})})
                except (ValueError,OSError,KeyError) as e:rows.append({'kind':'invalid_asset','id':p.name,'error':str(e)})
    from character_engine import starter_library
    if starter_library.LIB.exists():
        from rigging_engine.starter_profile import get as get_starter
        try:
            for r in starter_library.catalog()['rigs']:
                try:
                    _,hashes=get_starter(r['id']);status='calibrated';reason=None
                except (ValueError,OSError,KeyError,TypeError) as e:status='requires_calibration';reason=str(e);hashes=None
                anatomy_status='requires_anatomy';semantic=[];hand_anchors=[];foot_anchors=[];secondary_parts=[]
                if status=='calibrated':
                    from rigging_engine import anatomy
                    try:
                        review,_=anatomy.get(r['id']);profile,_=get_starter(r['id']);semantic=sorted(anatomy.channels(profile));hand_anchors=sorted(review.get('grips',{}));foot_anchors=sorted(review.get('feet',{}));secondary_parts=sorted(review.get('secondary_parts',[]));anatomy_status='reviewed'
                    except (ValueError,OSError,KeyError,TypeError):pass
                rows.append({'kind':'starter_rig','id':r['id'],'description':'Private body foundation for Character Atelier; legacy direct placement also supported','anatomy_status':anatomy_status,'semantic_joints':semantic,'reviewed_hand_anchors':hand_anchors,'reviewed_foot_anchors':foot_anchors,'reviewed_secondary_parts':secondary_parts,'status':status,'private_only':True,'profile_files':hashes,'reason':reason})
        except (ValueError,OSError,KeyError,TypeError) as e:rows.append({'kind':'invalid_asset','id':'private_starter','error':str(e)})
    if (starter_library.LIB/'portrait_catalog.json').is_file():
        from character_engine.portrait_collection import catalog as portrait_catalog
        try:
            rows.extend({'kind':'portrait_face',**r} for r in portrait_catalog())
        except (ValueError,OSError,KeyError,TypeError) as e:rows.append({'kind':'invalid_asset','id':'portrait_collection','error':str(e)})
    from physics_engine.mesh_cache import LIB as simlib,get as get_sim
    if simlib.exists():
        for p in sorted(simlib.iterdir()):
            if p.is_dir() and (p/'manifest.json').is_file():
                try:
                    _,m=get_sim(p.name);rows.append({'kind':'simulation_cache','id':p.name,'metadata':m})
                except (ValueError,OSError,KeyError) as e: rows.append({'kind':'invalid_asset','id':p.name,'error':str(e)})
    from director_engine.creative.requirements import revision
    for row in rows:
        if (row['kind'] in ('prop','articulated_rig') and row.get('metadata',{}).get('files')) or (row['kind']=='set' and ('architecture' in row or 'native_collection' in row)):
            row['revision_descriptor']=revision(row['kind'],row['id'])
    from visual_asset_engine.external_library import summaries
    rows.extend({'kind':'external_asset_source','id':r['source'],'metadata':r} for r in summaries())
    q=query.casefold();return [r for r in rows if q in str(r).casefold()]
