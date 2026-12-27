"""Exact surface assertions, native load evidence and encoded-review coverage.

The assertion describes required content, not the object's name. Verification
establishes the authored pixels and material binding, not their legibility in a film.
"""
import re
from .contracts import fields, require, identifier, text
from reference_engine.common import ROOT, read, digest

# Native saved-plan carriers with no authored story content. Their renderer
# remains available to replay older native plans; creative selection uses the
# registered physical/graphic authoring route instead.
SYMBOLIC_CARRIERS=frozenset(('phone','shelf_photo','ticket','homework','homework_desk','map_paper','map_stack','map_pile'))


def hash_value(value):
    require(isinstance(value,str) and re.fullmatch(r'[0-9a-f]{64}',value),'Expected SHA-256 fingerprint')
    return value


def check(raw):
    require(isinstance(raw,list) and 1<=len(raw)<=32,'Content requires 1–32 assertions')
    seen=set()
    for a in raw:
        if set(a)&{'native_text','native_image_sha256'}:
            fields(a,('surface',),('native_text','native_image_sha256'),'native surface assertion');identifier(a['surface']);require(len(a)==2,'Exactly one native content value required')
            if 'native_text' in a:text(a['native_text'],'native exact text',8192)
            else:hash_value(a['native_image_sha256'])
            key=(None,a['surface']);require(key not in seen,'Duplicate required native surface');seen.add(key);continue
        fields(a,('surface',),('mount','state','text','images','pixel_sha256'),'surface assertion')
        identifier(a['surface'])
        for k in ('mount','state'):
            if k in a:identifier(a[k])
        key=(a.get('mount'),a['surface']);require(key not in seen,'Duplicate required surface');seen.add(key)
        require(any(k in a for k in ('text','images','pixel_sha256')),'Content assertion needs exact text, image or artwork pixel hash')
        if 'pixel_sha256' in a:hash_value(a['pixel_sha256'])
        if 'text' in a:
            require(isinstance(a['text'],dict) and 1<=len(a['text'])<=32,'Expected exact text layer map')
            for k,v in a['text'].items():identifier(k);text(v,'required text',8192)
        if 'images' in a:
            require(isinstance(a['images'],dict) and 1<=len(a['images'])<=32,'Expected image layer map')
            for k,v in a['images'].items():
                identifier(k);fields(v,(),('sha256','photograph','revision','cast'),'required image')
                require('sha256' in v or 'photograph' in v,'Image assertion needs image hash or registered photograph')
                if 'sha256' in v:hash_value(v['sha256'])
                if 'photograph' in v:
                    identifier(v['photograph']);require('revision' in v,'Photograph revision required');hash_value(v['revision'])
                else:require(not set(v)&{'revision','cast'},'Cast and revision require photograph')
                if 'cast' in v:
                    require(isinstance(v['cast'],dict) and 1<=len(v['cast'])<=32,'Expected exact photograph role/identity map')
                    for role,identity in v['cast'].items():identifier(role);identifier(identity)
    return raw


def inspect_surface(asset,assertion,track,lo,hi):
    from physics_engine.assets import get
    from .displays import state_at
    d,m=get(asset);require('fabrication_evidence.json' in m['files'],'Required content is not fabricated artwork')
    e=read(d/'fabrication_evidence.json');surface=assertion['surface'];s=e['surfaces'].get(surface,{})
    require('artwork' in s,'Required named surface has no authored artwork: '+surface)
    stream=e.get('streams',{}).get(surface)
    if stream:
        require(track is not None and surface in track,'Required streamed surface has no canonical schedule')
        frames={}
        for f in range(lo,hi):
            state=state_at(track[surface],f);r=stream['states'][state]
            require(r['frame']==f and assertion.get('state',state)==state,'Required stream state differs')
            _assert_report(e,assertion,r,surface)
            frames[str(f)]=r['sha256']
        return {'asset':asset,'revision':digest(d/'manifest.json'),'content_sha256':e['content_sha256'],'surface':surface,'stream_frames':frames}
    display=e.get('displays',{}).get(surface);state=assertion.get('state')
    if display:
        require(state is not None and state in display['states'],'Required changing display needs a named state')
        require(track is not None and surface in track,'Required display has no schedule')
        keys=track[surface];require(state_at(keys,lo)==state and all(v==state for f,v in keys if lo<f<hi),'Required display state differs within canonical interval')
        art=display['states'][state]['artwork'];atlas=display['states'][state]['file']
    else:
        require(state is None,'Static artwork cannot satisfy a display state');art=s['artwork'];atlas='texture.png'
    report=e['artworks'][art];_assert_report(e,assertion,report,surface)
    return {'asset':asset,'revision':digest(d/'manifest.json'),'content_sha256':e['content_sha256'],'surface':surface,'artwork':art,'pixel_sha256':report['pixel_sha256'],'atlas':atlas,'atlas_sha256':m['files'][atlas],**({'state':state} if state is not None else {})}


def _assert_report(e,assertion,report,surface):
    layers={r['id']:r for r in report['layers']}
    if 'pixel_sha256' in assertion:require(assertion['pixel_sha256']==report['pixel_sha256'],'Required artwork pixels differ')
    for name,value in assertion.get('text',{}).items():
        r=layers.get(name,{});require(r.get('kind')=='text' and r.get('text')==value,'Exact required text differs on '+surface+'/'+name)
    for name,expected in assertion.get('images',{}).items():
        r=layers.get(name,{});require(r.get('kind')=='image','Missing required image layer '+name)
        if 'sha256' in expected:require(r['resource_sha256']==expected['sha256'],'Required image differs')
        if 'photograph' in expected:
            p=e.get('photographs',{}).get(r['resource'],{});require(p.get('asset')==expected['photograph'] and p.get('revision')==expected['revision'],'Required photograph differs')
            if 'cast' in expected:require({k:v['identity'] for k,v in p['dependencies']['cast'].items()}==expected['cast'],'Required photograph identities differ')

def _set_mount(asset,mount_id,surface):
    """The mounted prop and its rendered instance name, from the world manifest or a stud set."""
    from production_engine import world_library
    world=world_library.resolve_world(asset)
    if world is None:
        return world_library.require_legacy_library('set '+asset).set_mount(asset,mount_id,surface)
    mount=world.mount(mount_id);require(mount is not None,'Required mount absent')
    if mount.get('surface'):require(mount['surface']==surface,'Required content is not outward wall-mount surface')
    return mount['asset_id'],asset+'_'+mount['id']


def bind(kind,asset,instance,placement,assertions,lo,hi):
    check(assertions)
    from visual_asset_engine.construction.publication import native_metadata
    native=native_metadata(kind,asset) if kind in ('prop','set','articulated_rig') else None
    if native:
        d,m,r=native;result=[];timing=r['timing'];rows={x['frame']:x for x in r['frames']}
        if timing['animated']:
            a,z=timing['interval'];require(a<=lo<hi<=z,'Native content assertion outside authored clock');sample=[rows[timing['start']+f-a] for f in range(lo,hi)]
        else:sample=[rows[timing['start']]]
        for assertion in assertions:
            require(len(assertion)==2 and ('native_text' in assertion or 'native_image_sha256' in assertion),'Native content uses explicit native_text or native_image_sha256 assertion');key=assertion['surface'];wanted={'text':assertion['native_text']} if 'native_text' in assertion else {'image_sha256':assertion['native_image_sha256']}
            require(all(x['content'].get(key)==wanted for x in sample),'Native content differs within required interval: '+key)
            result.append({'instance':instance,'asset':asset,'revision':digest(d/'manifest.json'),'surface':key,'native_value':wanted})
        return result
    require(kind in ('prop','set'),'Content assertions bind props or named architectural mounts');result=[]
    for a in assertions:
        if kind=='set':
            require('mount' in a,'Set content requires a named architectural mount')
            target,name=_set_mount(asset,a['mount'],a.get('surface'));track=None
        else:
            require('mount' not in a,'Prop content cannot name a set mount');target=asset;name=instance;track=placement.get('display_tracks')
        result.append({'instance':name,**inspect_surface(target,a,track,lo,hi)})
    return result


def expected_samples(bindings,start,end,requested=None):
    """All required native frames, not only the first state or cut midpoint."""
    out={};work=0
    for r in bindings:
        for span in r['spans']:
            if 'content' not in span:continue
            a=max(start,span['local_start_frame']);z=min(end,span['local_end_frame'])
            work+=max(0,z-a)*len(span['content']);require(work<=1_000_000,'Required content frame budget exceeded')
            for f in range(a,z):
                if requested is not None and f not in requested:continue
                for p in span['content']:
                    key=(r['id'],p['instance'],p['surface'])
                    stable={k:v for k,v in p.items() if k!='stream_frames'}
                    item=out.setdefault(key,{'id':r['id'],**stable,'frames':[]})
                    require(all(item.get(k)==v for k,v in stable.items()),'Conflicting content in one native span')
                    if 'stream_frames' in p:
                        gf=span['start_frame']+f-span['local_start_frame']
                        expected_hash=p['stream_frames'][str(gf)]
                        samples=item.setdefault('stream_samples',{})
                        require(samples.get(str(f),expected_hash)==expected_hash,'Conflicting stream frame evidence')
                        samples[str(f)]=expected_hash
                    item['frames'].append(f)
    return [out[k] for k in sorted(out)]


def verify_receipts(bindings,report,length):
    if not any('content' in s for r in bindings for s in r['spans']):return
    requested=report.get('still_frames');start,end=report.get('rendered_frame_range',[0,length]);require(type(start) is int and type(end) is int and 0<=start<end<=length,'Invalid required-content render range')
    expected=expected_samples(bindings,start,end,set(requested) if requested is not None else None)
    require(report.get('required_content_loaded')==expected,'Required content load/frame receipts differ from native bake')


def renderer(bpy,scene,bindings,length):
    """Verify the actual selected material image for each required frame.
    Called at native frame write; never claims pixels or reading.
    """
    expected=expected_samples(bindings,0,length);targets={};rows=[];per_frame={}
    for p in expected:
        if 'native_value' in p:
            matches=[o for o in scene.objects if o.get('studio_native_instance')==p['instance'] and o.get('studio_native_asset_id')==p['asset'] and o.get('studio_native_component_id')==p['surface']]
            require(len(matches)==1 and matches[0].get('studio_native_revision')==p['revision'],'Required native content component missing or changed')
            row={**p,'frames':[]};rows.append(row);key=len(rows)-1;targets[key]=(matches[0],None,p)
            for f in p['frames']:per_frame.setdefault(f,[]).append(key)
            continue
        matches=[o for o in scene.objects if o.type=='MESH' and o.get('studio_asset_instance')==p['instance'] and o.get('studio_asset_id')==p['asset']]
        require(len(matches)==1,'Required artwork mesh missing or ambiguous')
        ob=matches[0];require(ob.get('studio_asset_revision')==p['revision'] and ob.get('studio_fabrication_content_sha256')==p['content_sha256'],'Required artwork mesh revision differs')
        mats=[(i,m) for i,m in enumerate(ob.data.materials) if m and m.get('studio_surface_id')==p['surface']];require(len(mats)==1,'Required material missing or ambiguous')
        index,mat=mats[0];require(any(q.material_index==index for q in ob.data.polygons),'Required material not assigned to a triangle')
        row={**p,'frames':[]};rows.append(row);key=len(rows)-1;targets[key]=(ob,mat,p)
        for f in p['frames']:per_frame.setdefault(f,[]).append(key)
    checked={};seen_frames=[set() for _ in rows]
    def observe(frame):
        for key in per_frame.get(frame,[]):
            ob,mat,p=targets[key];require(not ob.hide_render,'Required artwork hidden at render time')
            if 'native_value' in p:
                from visual_asset_engine.construction.native_publication import content_value
                require(content_value(ob)==p['native_value'],'Native content changed at render time')
                if frame not in seen_frames[key]:seen_frames[key].add(frame);rows[key]['frames'].append(frame)
                continue
            bs=mat.node_tree.nodes.get('Principled BSDF');require(bs is not None,'Required material lost shader');links=list(bs.inputs['Base Color'].links);require(len(links)==1 and links[0].from_node.type=='TEX_IMAGE','Required artwork lost direct image link')
            im=links[0].from_node.image;require(im is not None,'Required artwork image missing')
            path=bpy.path.abspath(im.filepath);actual=checked.get(path)
            if actual is None:actual=digest(path);checked[path]=actual
            expected_hash=p['stream_samples'][str(frame)] if 'stream_samples' in p else p['atlas_sha256']
            require(actual==expected_hash,'Wrong authored image on required surface at render time')
            if frame not in seen_frames[key]:seen_frames[key].add(frame);rows[key]['frames'].append(frame)
    def receipts():
        return [{**r,'frames':sorted(r['frames']),**({'stream_samples':{str(f):r['stream_samples'][str(f)] for f in sorted(r['frames'])}} if 'stream_samples' in r else {})} for r in rows if r['frames']]
    return observe,receipts
