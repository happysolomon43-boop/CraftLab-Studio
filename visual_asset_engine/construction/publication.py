"""One native publication contract, consumed by the existing Studio registries.

The .blend is the render authority; evaluated triangle samples are separately
fingerprinted engineering evidence. Neither is an accepted film. No GLB/OBJ
flattening is used for this representation.
"""
import collections.abc, math, os, shutil, tempfile, zipfile, json, hashlib
from pathlib import Path
from reference_engine.common import ROOT, digest, identifier, write
from production_engine import kernel as K
from visual_asset_engine.interoperability.coordinates import validate as coordinates
from visual_asset_engine.interoperability import dependencies as D
from . import surface_cache

SCHEMA='studio-native-publication/v1'
COLLECTION='StudioNativeSubject'
KINDS={'prop','set','articulated_rig','world_master'}
# Plus the surface evidence (surface_cache) and any pinned caches in the receipt.
CORE_FILES={'model.blend','native_receipt.json','lineage.json','source_inputs.zip'}
# Component kinds that carry triangle evidence, and those reduced to a digest.
SURFACE_KINDS=D.MESHABLE|{'INSTANCER'}
COMPONENT_KINDS=SURFACE_KINDS|D.NONMESH|{'ARMATURE','EMPTY','PROTOTYPE'}
MAX_FRAMES = int(os.environ.get("STUDIO_MAX_FRAMES", "108000"))
DEFAULT_CHUNK_FRAMES = 120
MAX_VERTICES=2_000_000   # per evaluated frame
MAX_TRIANGLES=4_000_000  # per evaluated frame
# Frames are streamed, so the sequence bound protects verification time, not RAM.
MAX_SEQUENCE_VERTICES=100_000_000
MAX_SEQUENCE_TRIANGLES=200_000_000
MAX_BYTES=2*1024**3


def kind_for(subject):
    kind=subject['kind']
    # A newly authored character is a native articulated actor, not a classic
    # avatar library record. The design still owns its semantic character identity.
    kind={'character':'articulated_rig','world':'world_master'}.get(kind,kind)
    K.need(kind in KINDS,'No native publication contract for '+kind)
    return kind


def vector(v,n=3):
    K.need(isinstance(v,list) and len(v)==n and all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=1000000 for x in v),'Finite native vector required');return v


def bounds(v):
    K.need(bool(v),'Empty native geometry');return [[min(x[i] for x in v) for i in range(3)],[max(x[i] for x in v) for i in range(3)]]


def union(boxes):
    return bounds([x for box in boxes for x in box])


def normalize_origin(kind,box):
    return [-(box[0][0]+box[1][0])/2,-(box[0][1]+box[1][1])/2,-box[0][2]] if kind=='prop' else [0,0,0]


def clock_info(clock,animated):
    from studio_core.types import parse_fps
    local=clock['local'];start,end,fps=(local[k] for k in ('start','end','fps'))
    K.integer(start,0,100000,'local start');K.integer(end,start+1,100000,'local end')
    fps_val=parse_fps(fps)
    fps_out=fps_val.num if fps_val.den==1 else fps_val.as_str()
    K.need(type(animated) is bool,'Explicit animation flag required')
    if animated:
        K.need(clock['mode']=='production','Animated native publication requires the production clock, not a diagnostic timeline')
        a,z=clock['production_interval'];K.integer(a,0,108000,'native production start');K.need(z-a==end-start and clock['frame_offset']==a-start,'Native clock mapping changed')
        K.need(end-start<=MAX_FRAMES,f'Native animated publication exceeds full-frame verification budget ({MAX_FRAMES} frames)')
    else:a=z=None
    return {'animated':animated,'fps':fps_out,'start':start,'end':end,'interval':[a,z] if animated else None}


def local_frames(timing):
    return list(range(timing['start'],timing['end'])) if timing['animated'] else [timing['start']]


def beat_mapping(timing,start,count,fps):
    """Return source/local frame mapping. No looping, stretching or restart at cuts."""
    from studio_core.types import parse_fps
    K.integer(start,0,108000,'beat start');K.integer(count,1,108000,'beat length')
    if not timing['animated']:return [(timing['start'],1)]
    a,z=timing['interval'];K.need(parse_fps(fps)==parse_fps(timing['fps']) and a<=start and start+count<=z,'Authored native animation must cover the whole consuming beat at the canonical FPS')
    return [(timing['start']+start-a+i,i+1) for i in range(count)]


def frame_offset(timing,beat_start):
    # Source key -> consuming Blender frame, where Blender frame 1 is beat start.
    return timing['interval'][0]-timing['start']-beat_start+1 if timing['animated'] else 0


def surface_frame(data,allow_empty=False):
    K.fields(data,('frame','components'));K.integer(data['frame'],0,100000,'native sample frame')
    K.need(isinstance(data['components'],dict) and (allow_empty or bool(data['components'])) and len(data['components'])<=1024,'Missing native surface components')
    nv=nt=0;boxes=[]
    for name,mesh in data['components'].items():
        identifier(name);K.fields(mesh,('vertices','triangles'));v,t=mesh['vertices'],mesh['triangles'];K.need(isinstance(v,list) and isinstance(t,list) and len(v)>=3 and bool(t),'Empty evaluated surface')
        nv+=len(v);nt+=len(t);K.need(nv<=MAX_VERTICES and nt<=MAX_TRIANGLES,'Native evaluated surface budget exceeded')
        for p in v:vector(p)
        K.need(all(isinstance(f,list) and len(f)==3 and len(set(f))==3 and all(type(i) is int and 0<=i<len(v) for i in f) for f in t),'Invalid evaluated triangle indices')
        boxes.append(bounds(v))
    return nv,nt,union(boxes) if boxes else None


def cache_table(receipt):
    table=receipt.get('caches',{})
    K.need(isinstance(table,dict) and len(table)<=D.MAX_CACHE_FILES,'Invalid native cache table')
    for name,sha in table.items():
        K.need(isinstance(name,str) and D.CACHE_NAME.match(name) is not None,'Invalid native cache name');K.sha(sha)
    return table


def member_names(directory,receipt):
    return CORE_FILES|surface_cache.files_present(directory)|set(cache_table(receipt))


def nonmesh_boxes(row,cs):
    """Validate the digests recorded for geometry without triangles."""
    expected={n for n,k in cs.items() if k in D.NONMESH};rows=row.get('nonmesh',{})
    K.need(isinstance(rows,dict) and set(rows)==expected,'Non-mesh component membership differs')
    boxes=[]
    for name,v in rows.items():
        K.fields(v,('kind','count','bounds','sha256'));K.need(v['kind']==cs[name],'Non-mesh component kind differs')
        K.integer(v['count'],0,100_000_000,'non-mesh element count');K.sha(v['sha256'])
        box=v['bounds'];K.need(isinstance(box,list) and len(box)==2,'Invalid non-mesh bounds');vector(box[0]);vector(box[1])
        K.need(all(a<=b for a,b in zip(*box)),'Inverted non-mesh bounds');boxes.append(box)
    return boxes


def verify_receipt(receipt,surfaces,model_sha):
    from studio_core.types import parse_fps
    K.fields(receipt,('schema','runtime','collection','kind','source_sha256','model_sha256','coordinates','origin_shift','timing','components','frames','bounds','size','capabilities','head','source_content','source_rigs','animation_sha256'),('caches',));cache_table(receipt)
    K.need(receipt['schema']==SCHEMA and receipt['collection']==COLLECTION and receipt['kind'] in KINDS,'Invalid native publication receipt');K.sha(receipt['source_sha256']);K.need(receipt['model_sha256']==model_sha,'Native model fingerprint differs')
    from blender_runtime import require_version
    K.need(isinstance(receipt['runtime'],list) and len(receipt['runtime'])==3 and all(type(x) is int and x>=0 for x in receipt['runtime']),'Invalid native runtime version');require_version(receipt['runtime']);coordinates(receipt['coordinates']);vector(receipt['origin_shift']);vector(receipt['size']);K.need(all(v>=0 for v in receipt['size']) and sum(v>0 for v in receipt['size'])>=2,'Invalid native bounds')
    t=K.fields(receipt['timing'],('animated','fps','start','end','interval'));parse_fps(t['fps']);K.integer(t['start'],0,100000,'native start');K.integer(t['end'],t['start']+1,100000,'native end');K.need(type(t['animated']) is bool,'Invalid native animation status')
    if t['animated']:
        K.need(isinstance(t['interval'],list) and len(t['interval'])==2,'Missing native production interval');a,z=t['interval'];K.integer(a,0,108000,'native interval start');K.integer(z,a+1,108000,'native interval end');K.need(z-a==t['end']-t['start']<=MAX_FRAMES,'Invalid native interval')
    else:K.need(t['interval'] is None,'Static asset cannot claim authored motion interval')
    cs=receipt['components'];K.need(isinstance(cs,dict) and 1<=len(cs)<=1024,'Invalid native component map');K.need(all(identifier(n)==n and typ in COMPONENT_KINDS for n,typ in cs.items()),'Invalid native component kind')
    K.need(receipt['kind']=='world_master' or not {'INSTANCER','PROTOTYPE'}&set(cs.values()),'Only a world master publishes instances')
    if receipt['kind']=='articulated_rig':K.need('ARMATURE' in cs.values() and isinstance(receipt['head'],dict),'Native actor needs armature and authored head landmark')
    else:K.need(receipt['head'] is None,'Only native actors declare head landmarks')
    if receipt['head'] is not None:
        h=K.fields(receipt['head'],('component','bone','point'));K.need(cs.get(h['component'])=='ARMATURE' and h['point'] in ('head','tail'),'Invalid native actor landmark');K.text(h['bone'],'head bone')
    caps=receipt['capabilities'];K.need(isinstance(caps,list) and caps==sorted(set(caps)) and set(caps)<={'native_collection','native_materials','native_evaluated_geometry','native_authored_motion','native_bone_deformation','bone_articulation','native_content','native_set'},'Invalid native capability declaration');K.need({'native_collection','native_evaluated_geometry','native_materials'}<=set(caps),'Missing native capability evidence')
    K.need(('native_authored_motion' in caps)==t['animated'] and ('native_set' in caps)==(receipt['kind']=='set') and ('bone_articulation' in caps)==(receipt['kind']=='articulated_rig'),'Native capability does not match representation')
    K.need(isinstance(receipt['source_content'],dict) and isinstance(receipt['source_rigs'],dict),'Invalid native source evidence');K.sha(receipt['animation_sha256'])
    K.need(all(cs.get(n)=='ARMATURE' and isinstance(proof,dict) and proof.get('errors')==[] for n,proof in receipt['source_rigs'].items()),'Native rig source proof failed or does not name a registered armature')
    if receipt['head'] is not None:K.need(receipt['head']['component'] in receipt['source_rigs'],'Head armature lacks source deformation proof')
    K.need(('native_content' in caps)==bool(receipt['source_content']) and ('native_bone_deformation' in caps)==bool(receipt['source_rigs']),'Unsubstantiated native content/rig capability')
    K.fields(surfaces,('schema','frames'));K.need(surfaces['schema']=='studio-native-surfaces/v1','Invalid surface evidence');rows=receipt['frames'];samples=surfaces['frames'];fs=local_frames(t);K.need(isinstance(rows,list) and isinstance(samples,collections.abc.Sequence),'Invalid native evaluated frames')
    numbers=samples.frame_numbers if hasattr(samples,'frame_numbers') else [r['frame'] for r in samples];K.need([r['frame'] for r in rows]==numbers==fs,'Incomplete native evaluated frame coverage')
    count=tri=0;boxes=[]
    for r,s in zip(rows,samples):
        K.fields(r,('frame','surface_sha256','state_sha256','bounds','head','content'),('nonmesh',));K.sha(r['state_sha256']);K.need(r['surface_sha256']==K.canonical(s),'Native surface sample differs');a,b,box=surface_frame(s,True);count+=a;tri+=b;K.need(count<=MAX_SEQUENCE_VERTICES and tri<=MAX_SEQUENCE_TRIANGLES,'Aggregate native surface budget exceeded');K.need(set(s['components'])=={n for n,k in cs.items() if k in SURFACE_KINDS},'Evaluated component membership differs')
        parts=([box] if box else [])+nonmesh_boxes(r,cs);K.need(bool(parts),'Native frame has no geometry');box=union(parts);K.need(r['bounds']==box,'Native evaluated bounds differ');boxes.append(box)
        if receipt['head'] is not None:vector(r['head']);K.need(all(a-1e-5<=v<=b+1e-5 for a,b,v in zip(*box,r['head'])),'Actor head is outside evaluated geometry')
        else:K.need(r['head'] is None,'Unexpected head sample')
        K.need(isinstance(r['content'],dict) and set(r['content'])==set(receipt['source_content']),'Invalid native content samples')
        for name,value in r['content'].items():
            K.need(name in cs and isinstance(value,dict) and set(value) in ({'text'},{'image_sha256'}),'Invalid native content component')
            if 'text' in value:K.need(cs[name]=='FONT' and isinstance(value['text'],str) and len(value['text'])<=32768,'Invalid native text')
            else:K.need(cs[name]=='MESH','Invalid native panel');K.sha(value['image_sha256'])
    for name,proof in receipt['source_content'].items():
        K.need(proof.get('pass') is True,'Native source content not verified')
        if 'text' in proof:K.need(all(r['content'][name]=={'text':proof['text']} for r in rows),'Native text differs from source proof')
        else:
            proof_samples=proof.get('samples',[]);K.need(isinstance(proof_samples,list) and bool(proof_samples),'Missing verified panel samples');times=[x['frame'] for x in proof_samples];K.need(times==sorted(set(times)) and times[0]==t['start'] and times[-1]==t['end']-1,'Incomplete source panel clock')
            for sample in proof_samples:
                K.need(sample.get('pass') is True,'Source panel assertion failed');K.sha(sample['sha256'])
            # Source inspection captures both sides of every discrete transition.
            # Check every evaluated frame against that step sequence, not only
            # the diagnostic boundary frames. Static assets cannot vary content.
            K.need(t['animated'] or len({x['sha256'] for x in proof_samples})==1,'Static native content changed over time')
            i=0
            for row in rows:
                while i+1<len(times) and times[i+1]<=row['frame']:i+=1
                K.need(row['content'][name]=={'image_sha256':proof_samples[i]['sha256']},'Native panel differs from source proof')
    overall=union(boxes);K.need(receipt['bounds']==overall and all(abs(a-(b-c))<1e-7 for a,b,c in zip(receipt['size'],overall[1],overall[0])),'Native publication bounds differ')
    if receipt['kind']=='prop':K.need(all(abs(x)<1e-5 for x in normalize_origin('prop',overall)),'Native prop normalization differs')
    return receipt


def verify_directory(directory,name,kind=None):
    d=Path(directory);K.need(d.is_dir() and not d.is_symlink(),'Invalid native registry directory');m=K.read(K.safe_file(d,'manifest.json'))
    K.fields(m,('schema','asset','native_kind','license','source','author','category','size','files','behavior'))
    K.need(m['schema']==3 and m['asset']==name and m['native_kind'] in KINDS and (kind is None or kind==m['native_kind']),'Invalid native asset registry identity')
    for k in ('license','source','author','category'):K.text(m[k],k)
    names=member_names(d,K.read(K.safe_file(d,'native_receipt.json')))
    K.need(set(m['files'])==names and {p.name for p in d.iterdir()}==names|{'manifest.json'},'Unexpected or missing native publication member')
    size=0
    for n,h in m['files'].items():
        f=K.safe_file(d,n);size+=f.stat().st_size;K.need(size<=MAX_BYTES and digest(f)==h,'Native publication member changed: '+n)
    r=K.read(d/'native_receipt.json');K.need(all(m['files'][n]==h for n,h in cache_table(r).items()),'Pinned cache differs from receipt');surfaces=surface_cache.load(d);verify_receipt(r,surfaces,m['files']['model.blend']);K.need(r['kind']==m['native_kind'] and r['size']==m['size'],'Native registry metadata differs from receipt')
    # Do not advertise ordinary rigid physics/attachment controls for arbitrary native geometry.
    K.need(m['behavior']=={'capabilities':[],'anchors':{},'joints':{}},'Native publication cannot claim unsupported legacy behavior')
    l=K.read(d/'lineage.json');K.fields(l,('schema','subject','construction_manifest_sha256','source_sha256','runtime','coordinates','clock','inputs_sha256'));K.need(l['schema']==SCHEMA and l['source_sha256']==r['source_sha256'] and l['coordinates']==r['coordinates'] and l['inputs_sha256']==m['files']['source_inputs.zip'],'Native publication lineage differs');identifier(l['subject']);K.sha(l['construction_manifest_sha256']);K.need(l['runtime']['version']==r['runtime'],'Native runtime lineage mismatch');K.sha(l['runtime']['sha256']);K.need(clock_info(l['clock'],r['timing']['animated'])==r['timing'],'Native publication clock lineage differs')
    verify_source_archive(d/'source_inputs.zip',l,r)
    return m,r


def registry_dir(kind,asset):
    identifier(asset)
    if kind=='articulated_rig':
        from rigging_engine.native_armature import LIB
    else:
        from physics_engine.assets import LIB
    return LIB/asset


def register(work,asset,kind,rights):
    """Atomic immutable registry commit, called only by the production publisher."""
    from production_engine.workspace import reservation
    work=Path(work);dest=registry_dir(kind,asset);dest.parent.mkdir(parents=True,exist_ok=True)
    from production_engine.inventory import _parse_static_dict
    reserved=_parse_static_dict(Path(__file__).resolve().parents[2]/'roblox_adapter/stages/propinfo.py','PROPS')  # read, never imported
    K.need(asset not in reserved,'Native publication conflicts with built-in prop')
    with reservation(dest.parent/('.'+asset+('.lock' if kind=='articulated_rig' else '.asset_lock'))):
        K.need(not dest.exists(),'Asset revision already exists');stage=Path(tempfile.mkdtemp(prefix='.native-',dir=dest.parent))
        try:
            names=member_names(work,K.read(K.safe_file(work,'native_receipt.json')))
            for n in names:shutil.copyfile(K.safe_file(work,n),stage/n)
            r=K.read(stage/'native_receipt.json');m={'schema':3,'asset':asset,'native_kind':kind,'license':rights['license'],'source':rights['source'],'author':rights['author'],'category':'native_collection','size':r['size'],'behavior':{'capabilities':[],'anchors':{},'joints':{}},'files':{n:digest(stage/n) for n in sorted(names)}}
            write(stage/'manifest.json',m);verify_directory(stage,asset,kind);os.rename(stage,dest)
        finally:
            if stage.exists():shutil.rmtree(stage)
    return dest,m


def archive_inputs(candidate,output):
    # Native archive retains source recipes/provenance, not executable imports.
    from .service import scan
    root=Path(candidate);files=scan(root/'inputs',exclude=());K.need(bool(files),'Missing registered construction inputs')
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for n,h in files.items():
            p=K.safe_file(root/'inputs',n);K.need(digest(p)==h,'Construction source changed while archiving');z.write(p,'inputs/'+n)
        for n in ('manifest.json','request.json','original_specification.json','native_receipt.json','reopened.json'):
            z.write(K.safe_file(root,n),'construction/'+n)
    return digest(output)


def native_metadata(kind,asset):
    d=registry_dir(kind,asset)
    if not (d/'manifest.json').is_file():return None
    raw=K.read(d/'manifest.json')
    if raw.get('schema')!=3:return None
    return d,*verify_directory(d,asset,kind)


def capabilities(r):return list(r['capabilities'])


def actor_samples(receipt,scene):
    """Use evaluated head and pose bounds, never a generic body proxy envelope."""
    timing=receipt['timing'];fps=getattr(scene,'production_fps',None);start=getattr(scene,'production_frame_start',None)
    K.need(type(fps) is int and type(start) is int,'Native actor requires canonical scene clock')
    count=round(scene.duration*fps);mapping=beat_mapping(timing,start,count,fps);rows={r['frame']:r for r in receipt['frames']};out=[]
    for src,local in mapping:
        r=rows[src];lo,hi=r['bounds'];K.need(all(a<b for a,b in zip(lo,hi)),'Native actor needs nondegenerate pose bounds');out.append({'time':(local-1)/fps,'min':lo,'max':hi,'head':r['head']})
    # CPU envelope queries can occur at the exclusive endpoint; hold last rendered sample.
    out.append({**out[-1],'time':scene.duration})
    return out


def validate_set_metadata(meta,asset):
    """A ``world-shell/v2`` walkable shell, or the stud metadata the Roblox renderer needs."""
    from production_engine import world_library
    K.need(world_library.resolve_world(asset) is None,'Set revision already exists')
    if isinstance(meta,dict) and meta.get('schema')=='world-shell/v2':
        from world_engine.architecture import compile_shell
        K.need(meta.get('name')==asset,'World shell name must match the set id')
        compile_shell(meta)
        return meta
    library=world_library.require_legacy_library('set '+asset+' with stud metadata')
    K.fields(meta,('use','look','surface','stage'),('lanes','spots'));K.text(meta['use'],'set use');K.need(meta['look'] in ('day','night','hall','hall_night','room','dusk','aerial','interior') and meta['surface'] in ('grass','concrete','tile','wood','carpet','asphalt'),'Invalid native set look or walking surface');v=vector(meta['stage'],4);K.need(v[0]<v[2] and v[1]<v[3],'Invalid native set stage')
    for k,n in [('lanes',4),('spots',3)]:
        rows=meta.get(k,[]);K.need(isinstance(rows,list) and len(rows)<=128,'Invalid native set placements')
        for row in rows:vector(row,n)
    library.check_new_set(asset)
    return meta


def register_set(work,asset,meta,revision):
    validate_set_metadata(meta,asset)
    if meta.get('schema')=='world-shell/v2':  # the published collection is the set; no renderer stub
        return registry_dir('set',asset)/'manifest.json'
    from production_engine import world_library
    recipe=Path(work)/'set_recipe.json';write(recipe,{'name':asset,'metadata':{**meta,'native_collection':revision},'objects':[{'kind':'library','prop':asset,'pos':[0,0,0]}]})
    return world_library.require_legacy_library('set '+asset).register_set(recipe)


def verify_source_archive(path,lineage,receipt):
    """Check the retained recipe snapshot against the original candidate manifest."""
    with zipfile.ZipFile(path) as z:
        names=z.namelist();K.need(len(names)==len(set(names)) and all(not n.endswith('/') for n in names),'Invalid native source archive membership')
        K.need(sum(i.file_size for i in z.infolist())<=MAX_BYTES,'Native source archive too large')
        for n in names:K.relative(n)
        manifest=z.read('construction/manifest.json');K.need(hashlib.sha256(manifest).hexdigest()==lineage['construction_manifest_sha256'],'Retained construction manifest changed');m=json.loads(manifest)
        K.need(m['subject']==lineage['subject'] and m['status']=='construction_candidate' and m['stage']=='final' and m['files']['model.blend']==lineage['source_sha256'] and m['coordinates_to_studs']==lineage['coordinates'] and m['clock']==lineage['clock'],'Retained candidate lineage mismatch')
        expected={'inputs/'+n:h for n,h in m['snapshot_files'].items()};expected.update({'construction/'+n:m['files'][n] for n in ('request.json','original_specification.json','native_receipt.json','reopened.json')})
        K.need(set(names)==set(expected)|{'construction/manifest.json'},'Retained source members differ')
        for n,h in expected.items():
            hash=hashlib.sha256()
            with z.open(n) as f:
                for chunk in iter(lambda:f.read(1024*1024),b''):hash.update(chunk)
            K.need(hash.hexdigest()==h,'Retained source bytes changed: '+n)
        reopened=json.loads(z.read('construction/reopened.json'))
        K.need(reopened.get('content')==receipt['source_content'] and reopened.get('rigs')==receipt['source_rigs'] and not reopened.get('errors'), 'Native source content or rig proof differs from accepted construction evidence')
