"""Publish fabricated physical and visual content into the ordinary managed prop registry."""
import hashlib
import json
import tempfile
import zipfile
from pathlib import Path
from .contracts import *
from reference_engine.common import read,write,digest

SCHEMA='studio-fabrication/v1'
ATTACHMENTS=('fabrication_recipe.json','fabrication_evidence.json','fabrication_inputs.zip','fabrication_source.obj')


def token(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()).hexdigest()


def content_fingerprint(reports):
    return token({name:{'pixel_sha256':a['pixel_sha256'],'content_layers':[r for r in a['layers'] if r['kind'] in ('text','image')]} for name,a in reports.items()})


def _recipe(spec,physical):
    fields(spec,('schema','resources','artworks')+ (('asset','logical_id','revision','license','author','source','category','surfaces','components') if physical else ()), ('displays','attachment','programs','assembly','art_direction','information','interaction','mechanisms','derivation','mechanism_system','prop_tier') if physical else (),label='fabrication recipe')
    require(spec['schema']==SCHEMA,'Unsupported fabrication schema');rs=spec['resources'];art=spec['artworks']
    require(isinstance(rs,dict) and len(rs)<=64,'Invalid resource map')
    for name,r in rs.items():identifier(name);resource_spec(r)
    require(isinstance(art,dict) and 1<=len(art)<=64,'Invalid artwork map')
    for name,a in art.items():identifier(name);require(isinstance(a,dict),'Artwork must be object')
    if physical:
        logical=identifier(spec['logical_id']);rev=integer(spec['revision'],1,999999,'revision');require(identifier(spec['asset'])==f'{logical}_v{rev}','Use logical_id_vN immutable asset name')
        for key in ('license','author','source','category'):text(spec[key],key,1024)
        if 'derivation' in spec:
            row=fields(spec['derivation'],('asset','revision_sha256','recipe_sha256','operation'),label='carrier derivation')
            identifier(row['asset'])
            import re
            require(row['asset']!=spec['asset'] and row['operation']=='stream_equivalent' and all(isinstance(row[k],str) and re.fullmatch('[0-9a-f]{64}',row[k]) for k in ('revision_sha256','recipe_sha256')),'Invalid carrier derivation')
        from .displays import definitions,attachment
        from .behavior import compile_recipe
        expanded,_=compile_recipe(spec)
        definitions(expanded);attachment(spec)
        from .assembly import validate_contract,verify_information
        validate_contract(spec);verify_information(spec,expanded)
        from .interaction import validate as validate_interaction
        validate_interaction(spec)
        from .mechanisms import validate as validate_mechanisms
        rows=validate_mechanisms(spec)
        from .linkages import validate as validate_system
        validate_system(spec,rows)
    return spec


def _compose(spec,blobs,other_used=()):
    from .composition import compose,png
    result={};records={};used=set();work=0
    for name,a in sorted(spec['artworks'].items()):
        w,h=size(a['size']);work+=w*h;require(work<=MAX_PIXELS,'Combined artwork pixel budget exceeded')
        im,report=compose(a,spec['resources'],blobs);result[name]=im;records[name]=report;used.update(report['resources'])
    require(used|set(other_used)==set(blobs),'Unused resource in fabrication recipe')
    return result,records


def _pack(path,blobs):
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for name,data in sorted(blobs.items()):
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED;z.writestr(info,data)


def _unpack(path,expected):
    with zipfile.ZipFile(path) as z:
        info=z.infolist();require(len(info)==len(expected) and set(i.filename for i in info)==set(expected),'Resource archive member mismatch')
        require(sum(i.file_size for i in info)<=MAX_INPUT_BYTES and all(not i.is_dir() and 0<i.file_size<=MAX_INPUT_BYTES for i in info),'Resource archive budget exceeded')
        blobs={i.filename:z.read(i) for i in info}
    require(all(hashlib.sha256(v).hexdigest()==expected[k] for k,v in blobs.items()),'Resource snapshot hash mismatch');return blobs


def _mesh_normalized(path):
    from studio_core.obj_import import load_obj_mesh
    mesh=load_obj_mesh(path);v=mesh['verts'];lo=[min(p[i] for p in v) for i in range(3)];hi=[max(p[i] for p in v) for i in range(3)];origin=[(lo[0]+hi[0])/2,lo[1],(lo[2]+hi[2])/2]
    mesh['verts']=[[p[i]-origin[i] for i in range(3)] for p in v];return mesh


def _build(spec,blobs,stage):
    from .composition import png
    from .surfaces import surface_specs,atlas,geometry
    authored=spec
    from .behavior import compile_recipe
    spec,schedules=compile_recipe(spec)
    from .streaming import build as build_streams
    streams,used=build_streams(authored,blobs)
    from .composition import image_bytes
    map_used=set();map_entries={}
    for sname,s in sorted(spec['surfaces'].items()):
        for mkey in ('normal_map','metallic_map','roughness_map'):
            if mkey not in s:continue
            ref=s[mkey]
            if ref in authored['artworks']:
                map_used.add(ref)
            elif ref in authored['resources']:
                require(authored['resources'][ref]['kind']=='image',f'Surface map {sname}.{mkey} must reference an image resource or artwork')
                map_used.add(ref)
            else:
                raise ValueError(f'Surface map {sname}.{mkey} references unknown artwork or image resource: {ref!r}')
    art,reports=_compose(spec,blobs,set(used)|{r for r in map_used if r in authored['resources']});surfaces=surface_specs(spec['surfaces'],art)
    for sname,s in sorted(surfaces.items()):
        row_maps={}
        for mkey in ('normal_map','metallic_map','roughness_map'):
            if mkey not in s:continue
            ref=s[mkey];fname=f'fabrication_map_{sname}_{mkey}.png'
            if ref in art:
                im=art[ref];data=png(im);source='artwork'
            else:
                im=image_bytes(blobs[ref]);data=png(im);source='resource'
            (stage/fname).write_bytes(data)
            entry={'ref':ref,'source':source,'file':fname,'sha256':hashlib.sha256(data).hexdigest(),'size':list(im.size)}
            if source=='resource':entry['resource_sha256']=hashlib.sha256(blobs[ref]).hexdigest()
            row_maps[mkey]=entry
        if row_maps:map_entries[sname]=row_maps
    from .displays import definitions, build_atlases
    displays=definitions(spec)
    art_mapped={s['artwork'] for s in surfaces.values() if 'artwork' in s}|{a for states in displays.values() for a in states['states'].values()}|{row['ref'] for rm in map_entries.values() for row in rm.values() if row['source']=='artwork'}
    require(set(art)==art_mapped,'Every composed artwork must be mapped onto a physical surface, surface map, or display state')
    texture,positions=atlas(surfaces,art);obj,face_surfaces,maps=geometry(spec['components'],surfaces,positions,texture.size)
    (stage/'fabrication_source.obj').write_text(obj,encoding='utf8');(stage/'texture.png').write_bytes(png(texture));write(stage/'fabrication_recipe.json',authored);_pack(stage/'fabrication_inputs.zip',blobs)
    # The existing registry normalizes position and re-encodes textures as RGBA.
    # Fingerprint the decoded atlas pixels, not the PNG compression representation.
    mesh=_mesh_normalized(stage/'fabrication_source.obj');mesh_hash=token(mesh)
    hashes={k:hashlib.sha256(v).hexdigest() for k,v in blobs.items()}
    e={'schema':SCHEMA,'asset':spec['asset'],'recipe_sha256':digest(stage/'fabrication_recipe.json'),'source_sha256':digest(stage/'fabrication_source.obj'),'resource_hashes':hashes,'resource_archive_sha256':digest(stage/'fabrication_inputs.zip'),'mesh_sha256':mesh_hash,'atlas_size':list(texture.size),'atlas_pixel_sha256':hashlib.sha256(texture.convert('RGBA').tobytes()).hexdigest(),'surfaces':surfaces,'tiles':positions,'face_surfaces':face_surfaces,'mappings':maps,'artworks':reports,'content_sha256':content_fingerprint(reports)}
    if map_entries:e['surface_maps']=map_entries
    if 'prop_tier' in authored:
        from .prop_tiers import gate_recipe
        e['prop_tier']=gate_recipe(authored,len(mesh['faces']),list(texture.size),positions)
    if displays:e['displays']=build_atlases(stage,displays,surfaces,art,texture,positions,reports,programs=set(schedules))
    if schedules:e['functional_tracks']=schedules
    if streams:
        e['streams']=streams;e['content_sha256']=token({'artworks':content_fingerprint(reports),'streams':streams})
    from .interaction import validate as validate_interaction
    if 'interaction' in authored:e['interaction_contract']=validate_interaction(authored,maps)
    from .mechanisms import validate as validate_mechanisms
    if 'mechanisms' in authored:e['mechanisms']=validate_mechanisms(authored,maps,mesh)
    if 'mechanism_system' in authored:
        from .linkages import simulate
        e['mechanism_system']=simulate(authored,e['mechanisms'],mesh,maps)
    if any(k in authored for k in ('assembly','art_direction','information')):
        from .assembly import validate_contract
        e['assembly_contract']=validate_contract(authored)
        from .assembly import verify_information
        verify_information(authored,spec,reports)
    from .photography import dependencies
    photos=dependencies(spec['resources'],blobs)
    if photos:e['photographs']=photos
    write(stage/'fabrication_evidence.json',e);return e


def compose_files(recipe,output):
    from .composition import resources,png
    import os
    recipe=Path(recipe);spec=_recipe(read(recipe),False);blobs=resources(spec['resources'],recipe.parent);art,report=_compose(spec,blobs);output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    from production_engine.workspace import reservation
    with reservation(output.parent/('.'+output.name+'.fabrication_lock')):
        require(not output.exists(),'Artwork output already exists; choose a fresh directory')
        with tempfile.TemporaryDirectory(prefix='.artwork-',dir=output.parent) as tmp:
            d=Path(tmp)/'output';d.mkdir()
            for name,im in art.items():(d/(name+'.png')).write_bytes(png(im))
            from .photography import dependencies
            write(d/'composition.json',{'schema':SCHEMA,'recipe':spec,'artworks':report,'resource_hashes':{k:hashlib.sha256(v).hexdigest() for k,v in blobs.items()},'photographs':dependencies(spec['resources'],blobs)});_pack(d/'fabrication_inputs.zip',blobs);os.rename(d,output)
    return {'output':str(output),'artworks':report,'published':False}


def publish(recipe):
    from .composition import resources
    from physics_engine.assets import register
    recipe=Path(recipe);spec=_recipe(read(recipe),True);blobs=resources(spec['resources'],recipe.parent)
    with tempfile.TemporaryDirectory(prefix='studio-fabrication-') as tmp:
        d=Path(tmp);_build(spec,blobs,d)
        from .displays import attachment
        return register(d/'fabrication_source.obj',spec['asset'],spec['license'],spec['source'],spec['author'],spec['category'],texture=d/'texture.png',extras=[d/n for n in ATTACHMENTS]+sorted(d.glob('fabrication_display_*.png'))+sorted(d.glob('fabrication_map_*.png')),behavior=attachment(spec))


def validate_publication(d,m):
    """Structural/hash checks usable in Blender's Python; no Pillow or font renderer.
    Full deterministic replay is a separate host-side inspect operation.
    """
    require(set(ATTACHMENTS)<=set(m['files']) and 'texture.png' in m['files'] and m['schema']==1,'Incomplete fabricated prop publication')
    spec=_recipe(read(d/'fabrication_recipe.json'),True);e=read(d/'fabrication_evidence.json')
    require(e['schema']==SCHEMA and e['asset']==m['asset']==spec['asset'],'Fabrication identity mismatch')
    for field,name in [('recipe_sha256','fabrication_recipe.json'),('source_sha256','fabrication_source.obj'),('resource_archive_sha256','fabrication_inputs.zip')]:require(e[field]==m['files'][name],'Fabrication dependency mismatch')
    require(all(m[k]==spec[k] for k in ('license','source','author','category')),'Fabrication rights metadata mismatch')
    require(set(e['resource_hashes'])==set(spec['resources']),'Fabrication resource metadata mismatch')
    mesh=read(d/'mesh.json');require(token(mesh)==e['mesh_sha256'],'Fabricated geometry changed')
    from .behavior import compile_recipe
    from .assembly import validate_contract
    authored=spec
    if any(k in spec for k in ('assembly','art_direction','information')):require(e.get('assembly_contract')==validate_contract(spec),'Assembly or artistic contract changed')
    from .streaming import validate as validate_streams
    validate_streams(authored,e.get('streams',{}),e['resource_hashes'])
    spec,schedules=compile_recipe(spec)
    from .assembly import verify_information
    verify_information(authored,spec,e['artworks'])
    require(e.get('functional_tracks',{})==schedules,'Functional schedule changed')
    from .surfaces import surface_specs,geometry
    surfaces=surface_specs(spec['surfaces'],spec['artworks']);require(surfaces==e['surfaces'],'Fabricated surface contract changed')
    require(set(e['tiles'])==set(surfaces),'Missing named atlas tile');w,h=e['atlas_size'];require(type(w) is int and type(h) is int and 0<w<=8192 and 0<h<=8192 and w*h<=MAX_PIXELS,'Invalid atlas extent')
    for name,(x,y,a,b) in e['tiles'].items():require(all(type(i) is int for i in (x,y,a,b)) and a>0 and b>0 and 0<=x<=w-a and 0<=y<=h-b,'Invalid atlas tile')
    obj,faces,maps=geometry(spec['components'],surfaces,e['tiles'],[w,h]);require(hashlib.sha256(obj.encode()).hexdigest()==e['source_sha256'] and faces==e['face_surfaces'] and maps==e['mappings'] and len(faces)==len(mesh['faces']),'Named surface mapping mismatch')
    from .interaction import validate as validate_interaction
    require(e.get('interaction_contract')==validate_interaction(authored,maps),'Interaction contract changed')
    from .mechanisms import validate as validate_mechanisms
    require(e.get('mechanisms')==validate_mechanisms(authored,maps,mesh),'Mechanism contract changed')
    if 'mechanism_system' in authored:
        from .linkages import simulate
        require(e.get('mechanism_system')==simulate(authored,e['mechanisms'],mesh,maps),'Mechanism system evidence changed')
    else:require('mechanism_system' not in e,'Unexpected linkage evidence')
    # Verify every vertex of each registered triangle belongs to its named atlas tile.
    for f,s in zip(mesh['faces'],faces):
        x,y,a,b=e['tiles'][s]
        for v in f:
            u,t=mesh['uvs'][v];require(x/w-1e-8<=u<=(x+a)/w+1e-8 and y/h-1e-8<=t<=(y+b)/h+1e-8,'Registered UV outside named surface')
    if 'prop_tier' in authored:
        from .prop_tiers import gate_recipe
        require(e.get('prop_tier')==gate_recipe(authored,len(mesh['faces']),e['atlas_size'],e['tiles']),'Prop tier evidence changed')
    else:require('prop_tier' not in e,'Unexpected prop tier evidence')
    require(set(e['artworks'])==set(spec['artworks']),'Artwork report mismatch')
    from .layout import expand
    for name,art in spec['artworks'].items():
        art=expand(art)
        report=e['artworks'][name];require(report['size']==art['size'] and len(report['layers'])==len(art['layers']),'Artwork layer report mismatch')
        for layer,row in zip(art['layers'],report['layers']):
            require(layer['id']==row['id'] and layer['kind']==row['kind'],'Artwork layer identity mismatch')
            if layer['kind']=='text':require(layer['text']==row['text'] and layer['font']==row['font'] and e['resource_hashes'][layer['font']]==row['font_sha256'],'Authored lettering report mismatch')
            if layer['kind']=='text' and 'rich' in layer:
                from .rich_text import receipt
                receipt(layer,row,e['resource_hashes'])
            if layer['kind']=='image':require(layer['resource']==row['resource'] and e['resource_hashes'][layer['resource']]==row['resource_sha256'],'Authored image report mismatch')
    require(e['content_sha256']==(token({'artworks':content_fingerprint(e['artworks']),'streams':e['streams']}) if e.get('streams') else content_fingerprint(e['artworks'])),'Content fingerprint mismatch')
    expected_maps={}
    for sname,s in sorted(surfaces.items()):
        rm={}
        for mkey in ('normal_map','metallic_map','roughness_map'):
            if mkey not in s:continue
            ref=s[mkey];source='artwork' if ref in spec['artworks'] else 'resource'
            require(source=='artwork' or (ref in spec['resources'] and spec['resources'][ref]['kind']=='image'),f'Invalid surface map reference: {sname}.{mkey}')
            rm[mkey]=(ref,source,f'fabrication_map_{sname}_{mkey}.png')
        if rm:expected_maps[sname]=rm
    actual_maps=e.get('surface_maps',{})
    require(isinstance(actual_maps,dict) and set(actual_maps)==set(expected_maps),'Fabricated surface map evidence mismatch')
    for sname,rm in expected_maps.items():
        am=actual_maps[sname]
        require(isinstance(am,dict) and set(am)==set(rm),'Fabricated surface map entry mismatch')
        for mkey,(ref,source,fname) in rm.items():
            row=am[mkey]
            require(isinstance(row,dict) and row.get('ref')==ref and row.get('source')==source and row.get('file')==fname,'Fabricated surface map metadata mismatch')
            require(fname in m['files'] and m['files'][fname]==row.get('sha256'),'Fabricated surface map file mismatch')
            require(isinstance(row.get('size'),list) and len(row['size'])==2 and all(type(v) is int and 0<v<=8192 for v in row['size']),'Invalid surface map dimensions')
            if source=='resource':require(row.get('resource_sha256')==e['resource_hashes'][ref],'Fabricated surface map resource hash mismatch')
    from .displays import validate_atlases,attachment
    validate_atlases(spec,e,m)
    require(attachment(spec)==m.get('behavior'),'Fabricated attachment contract mismatch')
    from .photography import dependencies
    require(dependencies(spec['resources'],hashes=e['resource_hashes'])==e.get('photographs',{}),'Photograph dependency mismatch')
    return e


def capabilities(e, manifest=None):
    result=['mapped_graphic_surface','static_graphic_content']
    if e.get('displays') or e.get('streams'):result.extend(['dynamic_display','functional_visual_state'])
    if e.get('photographs'):result.append('identity_bound_imagery')
    if any(l['kind']=='text' for a in e['artworks'].values() for l in a['layers']):result.append('authored_typography')
    if any(l['kind']=='image' for a in e['artworks'].values() for l in a['layers']):result.append('authored_surface_imagery')
    if manifest and 'attachment' in manifest.get('behavior',{}).get('capabilities',[]):result.append('attachment')
    from .production import tags
    result.extend(tags(e))
    return result


def inspect(asset,replay=False):
    from physics_engine.assets import get
    d,m=get(asset);e=validate_publication(d,m);result={'asset':asset,'revision':digest(d/'manifest.json'),'capabilities':capabilities(e,m),'evidence':e,'rendered_readability_verified':False,'replayed':False}
    if replay:
        from PIL import Image
        spec=read(d/'fabrication_recipe.json');blobs=_unpack(d/'fabrication_inputs.zip',e['resource_hashes'])
        with tempfile.TemporaryDirectory(prefix='fabrication-replay-') as tmp:
            fresh=_build(spec,blobs,Path(tmp));require(fresh==e,'Fabrication replay differs; inspect resource or renderer version')
            for states in e.get('displays',{}).values():
                for row in states['states'].values():
                    require(digest(Path(tmp)/row['file'])==digest(d/row['file']),'Display atlas replay differs')
            for rm in e.get('surface_maps',{}).values():
                for row in rm.values():
                    require(digest(Path(tmp)/row['file'])==digest(d/row['file']),'Surface map replay differs')
        with Image.open(d/'texture.png') as im:require(list(im.size)==e['atlas_size'] and hashlib.sha256(im.convert('RGBA').tobytes()).hexdigest()==e['atlas_pixel_sha256'],'Registered texture pixels mismatch')
        result['replayed']=True
    return result


def compose_frame(recipe,surface,frame,output):
    """Inspect a program frame without publishing or changing registered assets."""
    import copy,os
    from .behavior import Program
    from .composition import resources,compose,png
    from production_engine.workspace import reservation
    recipe=Path(recipe);spec=_recipe(read(recipe),True)
    require(surface in spec.get('programs',{}),'Unknown functional surface')
    state=Program(spec['programs'][surface]).at(frame)
    art=copy.deepcopy(spec['artworks'][spec['surfaces'][surface]['artwork']])
    art['data']={**art.get('data',{}),**state['data']}
    blobs=resources(spec['resources'],recipe.parent);im,report=compose(art,spec['resources'],blobs)
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    with reservation(output.parent/('.'+output.name+'.fabrication_lock')):
        require(not output.exists(),'Choose a fresh frame inspection directory')
        with tempfile.TemporaryDirectory(prefix='.fabrication-frame-',dir=output.parent) as tmp:
            d=Path(tmp)/'frame';d.mkdir()
            (d/'artwork.png').write_bytes(png(im))
            result={'surface':surface,'evaluation':state,'artwork':report,'recipe_sha256':digest(recipe),'published':False}
            write(d/'frame.json',result);os.rename(d,output)
    return {'output':str(output),**result}
