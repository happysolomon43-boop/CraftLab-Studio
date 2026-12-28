"""Character Atelier: one persistent native identity recipe, composable body resources.
Foundation resolution is explicit, deterministic and capability-aware. No false calibration.
"""
from pathlib import Path
from reference_engine.common import ROOT,read,write,digest,identifier,finite
from roblox_adapter.characters import starter_library as L

SCHEMA='character-atelier/v1'
NEEDS={'held_objects','precise_contacts','secondary_physics','custom_proportions','deforming_garments','custom_geometry','hand_contacts','foot_contacts'}


def require(ok,msg):
    if not ok:raise ValueError(msg)


def intent(spec):
    require(isinstance(spec,dict) and set(spec)<={'body_style','preferred_styles','allow_native_fallback','needs','portrait','foundation_edits'} and 'body_style' in spec,'Invalid Character Atelier intent')
    require(spec['body_style'] in set(L.RIGS)|{'custom','auto'},'Unknown character body style')
    require(type(spec.get('allow_native_fallback',False)) is bool,'Fallback permission must be boolean')
    preferred=spec.get('preferred_styles',[]);require(isinstance(preferred,list) and all(isinstance(x,str) and x in L.RIGS for x in preferred) and len(set(preferred))==len(preferred) and (not preferred or spec['body_style']=='auto'),'Preferred body styles require auto resolution')
    needs=spec.get('needs',[]);require(isinstance(needs,list) and all(isinstance(x,str) for x in needs) and len(set(needs))==len(needs) and set(needs)<=NEEDS,'Unknown character capability requirement')
    if 'foundation_edits' in spec:
        from rigging_engine.foundation_native import validate_edits
        validate_edits(spec['foundation_edits']);require(spec['body_style'] in L.RIGS,'Native Starter sculpt requires an explicit foundation');require(not set(needs)&{'held_objects','hand_contacts','foot_contacts','secondary_physics','precise_contacts'},'Sculpted Starter needs new contact/secondary calibration before these capabilities can be claimed')
    return spec


def check_components(data,review):
    require(not data.get('custom_body_uv') and not data.get('imported_model'),'Starter wardrobe adapter requires native R6 atlas')
    require(data.get('rig','R6')=='R6' and set(data['parts'])==set(L.PRIMARY),'Starter wardrobe adapter requires canonical native R6 parts')
    if 'native_uv_sha256' in review:
        from roblox_adapter.rigging.anatomy import native_uv_sha256
        require(native_uv_sha256(data['parts'])==review['native_uv_sha256'],
                'Native body UVs differ from the calibrated wardrobe atlas')
    require(not any(data.get('head_sculpt',{}).values()),'Custom head sculpt requires native geometry')
    require(not data.get('body_pbr'),'Starter surface mapping does not yet transfer PBR maps')
    require(all(abs(v-1)<1e-8 for k,v in data.get('proportions',{}).items() if k!='height'),'Starter foundation supports uniform height only; custom body proportions require native geometry')
    require(all(p['texture']=='body.png' for n,p in data['parts'].items() if n!='Head'),'Unsupported native per-limb texture layout')
    for a in data['accessories']:
        require('surface_fit_evidence' not in a,'Native R6 surface fit cannot certify Starter garment fit; use starter_fit against actual body mesh')
        if 'starter_fit' in a:
            from rigging_engine.foundation_native import validate_garment_fit
            validate_garment_fit(a['starter_fit']);require(not set(a['starter_fit']['body_meshes'])&set(review.get('omit_meshes',[])),'Starter garment cannot fit omitted meshes')
        row=review['attachments'].get(a['part'])
        require(row is not None and a.get('category','identity') in row['categories'],'No reviewed fit for component '+str(a['id'])+' ('+a['part']+')')
    require(len({str(a['id']) for a in data['accessories']})==len(data['accessories']),'Duplicate assembled component IDs')


def resolve(data,spec,folder,library=None):
    """Resolve an identity exactly once. Outfits must retain the selected foundation."""
    from studio_core.actor_contract import require_planar_face
    require_planar_face(data,'atelier starter assembly')
    from roblox_adapter.rigging import anatomy
    from character_engine import portrait
    intent(spec);style=spec['body_style'];needs=sorted(spec.get('needs',[]));chosen='native';reason='custom_body_requested';hashes={};failures=[]
    candidates=spec.get('preferred_styles',['blocky']) if style=='auto' else ([style] if style!='custom' else [])
    for candidate in candidates:
        try:
            from roblox_adapter.rigging.contact_craft import supported
            # Existing unsupported capabilities retain the native path; calibrated hand support is opt-in.
            require(set(needs)<={'held_objects','hand_contacts','foot_contacts','secondary_physics'},'Requested capabilities need native character support: '+', '.join(needs))
            review,files=anatomy.get(candidate,library);check_components(data,review)
            require(supported(review,[n for n in needs if n!='secondary_physics']),'Requested capabilities need reviewed limb anchors: '+', '.join(needs))
            if 'secondary_physics' in needs:
                from roblox_adapter.rigging.component_dynamics import supports
                require(supports(review,data),'Requested secondary physics needs reviewed compatible component regions')
            require('face_design' in data,'Starter assembly requires native layered face design')
            chosen=candidate;hashes=files;reason='reviewed_compatible_foundation';break
        except (ValueError,FileNotFoundError,KeyError) as e:
            failures.append({'foundation':candidate,'reason':str(e) if isinstance(e,ValueError) else 'Required local calibration or asset is unavailable'})
    if chosen=='native' and style!='custom':
        if not spec.get('allow_native_fallback',style=='auto'):
            raise ValueError('Cannot assemble a requested body foundation: '+('; '.join(x['foundation']+': '+x['reason'] for x in failures) or 'No preferred body style supplied'))
        reason='native_fallback' if failures else 'no_preferred_foundation'

    if 'foundation_edits' in spec:
        require(chosen==style and chosen!='native','Sculpted Starter cannot silently fall back to native R6')
        _,source=L.asset('rigs',chosen,library);edits=spec['foundation_edits'];require(edits['source_sha256']==source['sha256'],'Starter sculpt source changed')
        from roblox_adapter.rigging import starter_profile
        profile,_=starter_profile.get(chosen,library);require(set(edits['meshes'])<=set(profile['probe']['visible_meshes'])-set(review.get('omit_meshes',[])),'Starter sculpt must select reviewed visible meshes')
    art=None
    if 'portrait' in spec:
        require('face_design' in data,'HD portrait composition requires native facial design')
        art=portrait.build(folder,spec['portrait'],library)
    return {'schema':SCHEMA,'body_style':style,'foundation':chosen,'foundation_candidates':candidates,'foundation_explicit':style!='auto' or bool(spec.get('preferred_styles')),'resolution_reason':reason,'candidate_failures':failures,'needs':needs,'profile_files':hashes,'portrait':art,'private_only':bool(art or chosen!='native'),**({'foundation_edits':spec['foundation_edits']} if 'foundation_edits' in spec else {})}


def remap_image(source, size, patches, color):
    from PIL import Image
    from character_engine.portrait import pixels
    out=Image.new('RGBA',tuple(size),tuple(color)+(255,))
    for p in patches:
        a=pixels(p['source'],source.size);b=pixels(p['destination'],out.size)
        piece=source.crop(a).convert('RGBA')
        if p['flip_x']:piece=piece.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if p['rotation']:piece=piece.rotate(p['rotation'],expand=True)
        piece=piece.resize((b[2]-b[0],b[3]-b[1]),Image.Resampling.LANCZOS);out.alpha_composite(piece,b[:2])
    return out


def geometry_texture(source, map_path, size, color):
    """Sample a calibrated PNG containing packed 12-bit source UV coordinates."""
    import numpy as np
    import cv2
    from PIL import Image

    with Image.open(map_path) as image:
        require(image.mode=='RGB' and image.size==tuple(size),'Invalid wardrobe geometry map image')
        uv=np.asarray(image,dtype=np.uint16)
    u=(uv[:,:,0]<<4)|(uv[:,:,2]>>4)
    v=(uv[:,:,1]<<4)|(uv[:,:,2]&15)
    mapped=(u<4095)&(v<4095)
    require(bool(mapped.any()),'Empty wardrobe geometry map')
    x=u.astype(np.float32)*(source.width/4094)-.5
    y=v.astype(np.float32)*(source.height/4094)-.5
    rgba=cv2.remap(np.asarray(source),x,y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    rgba[~mapped]=tuple(color)+(255,)
    return Image.fromarray(rgba)


def surfaces(data,folder,library=None):
    """Derive outfit-specific UV images from the immutable native character atlas."""
    from PIL import Image
    from roblox_adapter.rigging import anatomy
    import shutil
    info=data['atelier'];root=folder/'atelier_surfaces'
    if root.exists():shutil.rmtree(root)
    data.pop('atelier_surfaces',None)
    if info['foundation']=='native':return
    review,hashes=anatomy.get(info['foundation'],library);require(info['profile_files']==hashes,'Character calibration changed; create a new identity version')
    check_components(data,review);root.mkdir()
    color=[round(v*255) for v in data['parts']['Head']['color']]
    with Image.open(folder/'body.png') as im:
        source=im.convert('RGBA')
        result=[]
        for i,row in enumerate(review['body_targets']):
            rel=f'atelier_surfaces/body_{i:02d}.png';p=folder/rel
            if row.get('skin_fill'):
                image=Image.new('RGBA',tuple(row['size']),tuple(color)+(255,))
            elif 'geometry_map' in row:
                map_path=anatomy.geometry_map(info['foundation'],row,library)
                image=geometry_texture(source,map_path,row['size'],color)
            else:
                image=remap_image(source,row['size'],row['patches'],color)
            image.save(p,compress_level=3)
            result.append({'file':rel,'sha256':digest(p),'target':row['target']})
    data['atelier_surfaces']=result


def get_avatar(name,root=None):
    """Lightweight source-bound metadata check, usable inside Blender without Pillow."""
    root=Path(root or ROOT/'assets'/'avatars_classic');folder=root/identifier(name);path=folder/'avatar.json'
    require(not folder.is_symlink() and not path.is_symlink(),'Linked Atelier character')
    doc=read(path);info=doc.get('atelier')
    if info is None:return folder,doc,None
    manifest=read(folder/'character_manifest.json');require(manifest.get('asset')==name and manifest.get('files',{}).get('avatar.json')==digest(path),'Atelier identity changed')
    require(info.get('schema')==SCHEMA and info['foundation'] in set(L.RIGS)|{'native'},'Invalid Atelier identity')
    return folder,doc,info


def binding(name,root=None,library=None):
    from roblox_adapter.rigging import anatomy
    folder,doc,info=get_avatar(name,root)
    if info is None or info['foundation']=='native':return None
    rig=info['foundation'];review,hashes=anatomy.get(rig,library);require(hashes==info['profile_files'],'Atelier foundation calibration changed')
    check_components(doc,review)
    if 'foundation_edits' in info:
        from rigging_engine.foundation_native import validate_edits
        edits=validate_edits(info['foundation_edits']);_,source=L.asset('rigs',rig,library);require(edits['source_sha256']==source['sha256'],'Starter sculpt source changed')
    manifest=read(folder/'character_manifest.json');rows=doc['atelier_surfaces']
    require(len(rows)==len(review['body_targets']),'Missing wardrobe surface maps')
    bound={**hashes,'avatar':digest(folder/'avatar.json'),'character_manifest':digest(folder/'character_manifest.json')}
    for i,(row,target) in enumerate(zip(rows,review['body_targets'])):
        rel=f'atelier_surfaces/body_{i:02d}.png';require(row['file']==rel and row['target']==target['target'] and manifest['files'].get(rel)==row['sha256'] and not (folder/rel).is_symlink() and not (folder/'atelier_surfaces').is_symlink() and digest(folder/rel)==row['sha256'],'Atelier wardrobe texture changed')
        bound[rel]=row['sha256']
    for a in doc['accessories']:
        if a.get('texture'):
            rel=a['texture'];require(Path(rel).name==rel and not (folder/rel).is_symlink() and manifest['files'].get(rel)==digest(folder/rel),'Atelier accessory texture changed');bound[rel]=manifest['files'][rel]
    return {'starter':rig,'atelier_avatar':name,'files':bound,'component_count':len(doc['accessories']),**({'foundation_edits':info['foundation_edits']} if 'foundation_edits' in info else {}),**({'starter_fits':{str(a['id']):a['starter_fit'] for a in doc['accessories'] if 'starter_fit' in a}} if any('starter_fit' in a for a in doc['accessories']) else {})}


def implicit(actors,raw,joint_tracks=None):
    """Resolve character metadata, not agent-specific backend instructions."""
    joint_tracks={} if joint_tracks is None else joint_tracks
    require(isinstance(joint_tracks,dict) and set(joint_tracks)<=set(actors),'Unknown actor in semantic articulation')
    out=dict(raw)
    for role,a in actors.items():
        # Existing legacy avatars remain unchanged; only managed Atelier metadata opts in.
        if getattr(a,'atelier',None) is None:continue
        b=binding(a.avatar)
        if b is None:continue
        require(role not in out,'Character Atelier foundation conflicts with manual rig override: '+role)
        out[role]={'starter':b['starter'],'atelier_avatar':a.avatar,**({'joint_tracks':joint_tracks[role]} if role in joint_tracks else {})}
    require(all(role in out and 'atelier_avatar' in out[role] for role in joint_tracks),'Semantic articulation needs a reviewed compatible Atelier foundation')
    return out


def portrait_key(folder,manifest,state,face_uv,cache=None,portrait=None,motion=None):
    from character_engine import faces
    import hashlib,json
    require(isinstance(state,dict) and {'emotion','strength','gaze','blink','viseme'}<=set(state)<={'emotion','strength','gaze','blink','viseme','face_asset'} and state['emotion'] in faces.MOODS and type(state['strength']) is int and state['strength'] in faces.STRENGTH and type(state['gaze']) is int and state['gaze'] in (-1,0,1) and type(state['blink']) is int and state['blink'] in (0,1,2) and state['viseme'] in faces.VISEMES,'Invalid canonical facial state')
    if portrait is None and (folder/'avatar.json').is_file():portrait=(read(folder/'avatar.json').get('atelier') or {}).get('portrait')
    keys=faces.paths(state,portrait);hashes=[];cache={} if cache is None else cache
    for key in keys:
        if key not in cache:
            p=folder/key;require(not p.is_symlink() and not p.parent.is_symlink() and key in manifest['files'] and digest(p)==manifest['files'][key],'Facial layer changed: '+key);cache[key]=manifest['files'][key]
        hashes.append(cache[key])
    ident=hashlib.sha256(json.dumps([keys,hashes,face_uv,motion] if motion is not None else [keys,hashes,face_uv],sort_keys=True).encode()).hexdigest()
    return ident,hashes


def validate_portrait_timeline(data,role,spec,bake_path):
    """Check frame-to-image correspondence as well as image integrity inside the renderer."""
    from roblox_adapter.rigging import anatomy
    folder,_,info=get_avatar(spec['atelier_avatar']);review,_=anatomy.get(spec['starter']);manifest=read(folder/'character_manifest.json');portrait_info=info.get('portrait')
    evidence=data.get('atelier_portraits',{}).get(role);require(isinstance(evidence,dict) and evidence.get('private_only') is True and len(evidence.get('frames',[]))==len(data['frames']),'Missing canonical portrait timeline')
    require(set(evidence['frames'])==set(evidence['images']),'Portrait timeline/image set differs')
    base=Path(bake_path).resolve().parent;checked={};cache={}
    for i,frame in enumerate(data['frames']):
        key,layers=portrait_key(folder,manifest,frame['actors'][role].get('facial'),review['face_uv'],cache,portrait_info,frame['actors'][role].get('mouth_motion'))
        require(evidence['frames'][i]==key,'Portrait does not correspond to canonical frame '+str(i))
        row=evidence['images'][key];require(row.get('layers')==layers,'Portrait layer evidence differs')
        if key not in checked:
            rel=f'atelier_portraits/{key}.png';p=base/rel
            require(row.get('file')==rel and not p.is_symlink() and not p.parent.is_symlink() and digest(p)==row.get('sha256'),'Portrait image missing or changed')
            checked[key]=p
    return evidence,checked


def prepare_portraits(data,bake_path):
    """Compose only actually used frame states, on the host, with exact canonical frame IDs.
    The renderer receives content-addressed relative PNGs and verifies each before loading.
    """
    from studio_core.actor_contract import require_planar_face
    from character_engine import portrait,faces
    from PIL import Image
    import os,tempfile
    from roblox_adapter.rigging import anatomy
    from character_engine.facial_animation import prepare_native, compose_managed
    prepare_native(data,bake_path)
    base=Path(bake_path).resolve().parent;out=base/'atelier_portraits';report={}
    for role,spec in data.get('articulated',{}).items():
        if 'atelier_avatar' not in spec:
            if 'starter' in spec and any(f['actors'][role].get('vis',True) for f in data['frames']):require(False,'Visible Starter character requires a layered Character Atelier identity: '+role)
            continue
        folder,doc,info=get_avatar(spec['atelier_avatar']);require_planar_face(doc,'atelier.prepare_portraits')
        review,_=anatomy.get(spec['starter']);portrait_info=info.get('portrait')
        current=binding(spec['atelier_avatar']);require(current['files']==spec['files'],'Atelier changed before portrait preparation')
        manifest=read(folder/'character_manifest.json');states={};timeline=[];cache={}
        for frame in data['frames']:
            state=frame['actors'][role].get('facial');require(state is not None,'Atelier requires native facial state')
            motion=frame['actors'][role].get('mouth_motion')
            ident,hashes=portrait_key(folder,manifest,state,review['face_uv'],cache,portrait_info,motion)
            if ident not in states:
                im=compose_managed(folder,state,portrait_info,motion) if motion is not None else portrait.compose_frame(folder,state,portrait_info);box=portrait.pixels(review['face_uv'],im.size)
                canvas=Image.new('RGBA',im.size);canvas.alpha_composite(im.resize((box[2]-box[0],box[3]-box[1]),Image.Resampling.LANCZOS),box[:2]);out.mkdir(exist_ok=True);require(not out.is_symlink(),'Linked portrait output directory')
                rel=f'atelier_portraits/{ident}.png';dest=base/rel
                with tempfile.NamedTemporaryFile(dir=out,suffix='.png',delete=False) as tf:temp=Path(tf.name)
                try:canvas.save(temp,compress_level=3);os.replace(temp,dest)
                finally:temp.unlink(missing_ok=True)
                states[ident]={'file':rel,'sha256':digest(dest),'layers':hashes}
            timeline.append(ident)
        report[role]={'frames':timeline,'images':states,'private_only':True}
    if report:data['atelier_portraits']=report
    else:data.pop('atelier_portraits',None)
    return report
