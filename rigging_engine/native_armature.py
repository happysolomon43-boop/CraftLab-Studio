"""Registered, explicitly mapped armatures in the native scene renderer.

The host scene supplies each actor's root motion (and camera framing) through an
optional root object; the visible rig is external. Domain-specific rig families
plug in through ``register_rig_plugin`` -- core code imports none of them.
"""
import dataclasses, math, os, shutil, tempfile
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from reference_engine.common import ROOT, identifier, read, write, digest
from studio_core.types import parse_fps
LIB=ROOT/'assets'/'articulated_library'
MAX_CACHE_FRAMES=100_000


@dataclasses.dataclass(frozen=True)
class RigPlugin:
    """A rig family selected by ``key`` appearing in an actor's articulated spec.

    bind(scene, actor, spec) -> placement stored in ``scene.articulated``
    install(bpy, scene, rigs, data, report, **context) -> frame updater or None
    finalize(scene, placements)  after every actor is bound
    prepare(actors, raw)         before baking (for example face tracks)
    """

    key: str
    bind: Callable
    install: Callable | None = None
    finalize: Callable | None = None
    prepare: Callable | None = None


_RIG_PLUGINS: dict[str, RigPlugin] = {}
# Spec keys only an adapter can serve, mapped to how to enable it.
_ADAPTER_KEYS = {'starter': 'import roblox_adapter (or set STUDIO_ADAPTERS=roblox_adapter)'}


def register_rig_plugin(key, bind_fn, install_fn=None, *, finalize_fn=None, prepare_fn=None):
    """Register a rig family. Re-registering the same functions is a no-op replacement."""
    identifier(key)
    if key in ('asset', 'scale', 'bounds', 'ground_mesh', 'attachments'):
        raise ValueError('Rig plugin key collides with a core articulated field: ' + key)
    fns = (bind_fn, install_fn, finalize_fn, prepare_fn)
    if not callable(bind_fn) or any(f is not None and not callable(f) for f in fns):
        raise ValueError('Rig plugin needs a callable bind function')
    old = _RIG_PLUGINS.get(key)
    if old is not None:
        name = lambda f: None if f is None else (getattr(f, '__module__', None), getattr(f, '__qualname__', None))
        if [name(f) for f in (old.bind, old.install, old.finalize, old.prepare)] != [name(f) for f in fns]:
            raise ValueError('A different rig plugin is already registered for ' + key)
    plugin = _RIG_PLUGINS[key] = RigPlugin(key, *fns)
    return plugin


def unregister_rig_plugin(key):
    _RIG_PLUGINS.pop(key, None)


def rig_plugin(spec):
    """The plugin claiming an actor spec, or None for a core registry asset."""
    found = [p for k, p in _RIG_PLUGINS.items() if k in spec]
    if len(found) > 1:
        raise ValueError('Articulated actor matches more than one rig plugin')
    return found[0] if found else None


def prepare_actors(actors, raw):
    """Run every plugin's pre-bake preparation for the actors it claims."""
    for plugin in list(_RIG_PLUGINS.values()):
        claimed = {r: s for r, s in raw.items() if isinstance(s, dict) and plugin.key in s}
        if claimed and plugin.prepare is not None:
            plugin.prepare(actors, claimed)


def validate_action(doc):
    if doc.get('schema')!='skeletal-action/v1':raise ValueError('Invalid skeletal action')
    bones=doc['rig']['bones'];names=set()
    for b in bones:
        n=b['name'];p=b.get('parent');R=b['rest_rotation']
        if not isinstance(n,str) or not n or n in names or (p is not None and p not in names):raise ValueError('Invalid bone hierarchy')
        if len(R)!=3 or any(len(row)!=3 or any(not math.isfinite(x) for x in row) for row in R):raise ValueError('Invalid rest rotation')
        if any(abs(sum(R[k][i]*R[k][j] for k in range(3))-(i==j))>1e-5 for i in range(3) for j in range(3)):raise ValueError('Rest rotation not orthonormal')
        det=R[0][0]*(R[1][1]*R[2][2]-R[1][2]*R[2][1])-R[0][1]*(R[1][0]*R[2][2]-R[1][2]*R[2][0])+R[0][2]*(R[1][0]*R[2][1]-R[1][1]*R[2][0])
        if abs(det-1)>1e-5:raise ValueError('Improper rest rotation')
        names.add(n)
    shape_tracks=doc.get('shape_tracks',[])
    if not isinstance(shape_tracks,list) or len(shape_tracks)>256:raise ValueError('Invalid facial shape tracks')
    shape_ids=set()
    for track in shape_tracks:
        ident=(track['object'],track['shape']);keys=track['keys']
        if not all(isinstance(x,str) and x for x in ident) or ident in shape_ids or not isinstance(keys,list) or not 1<=len(keys)<=20000:raise ValueError('Invalid shape track identity or size')
        shape_ids.add(ident);last_shape=-1
        for k in keys:
            if len(k)!=2 or not all(math.isfinite(x) for x in k) or not 0<=k[0] or k[0]<=last_shape or not 0<=k[1]<=1:raise ValueError('Invalid facial key timing/value')
            last_shape=k[0]
    frames=doc['frames'];last=-1
    if not names or not 2<=len(frames)<=20000:raise ValueError('Invalid action size')
    for f in frames:
        t=f['time'];q=f['rotation_quaternions']
        if not math.isfinite(t) or t<0 or t<=last or f['missing_bones'] or set(q)!=names:raise ValueError('Incomplete action or invalid time')
        last=t
        for v in q.values():
            if len(v)!=4 or not all(math.isfinite(x) for x in v) or abs(sum(x*x for x in v)-1)>1e-4:raise ValueError('Invalid quaternion')
    if frames[0]['time']!=0:raise ValueError('Action must begin at zero')
    if 'root_motion' in doc:
        r=doc['root_motion']
        if not isinstance(r,dict) or set(r)!={'bone','space','keys'} or r['space']!='armature_rest_delta' or r['bone'] not in {b['name'] for b in bones if b.get('parent') is None}:raise ValueError('Root motion needs an explicit root bone and armature-space rest delta')
        keys=r['keys']
        if not isinstance(keys,list) or len(keys)!=len(frames):raise ValueError('Root motion must cover every authored action sample')
        for key,f in zip(keys,frames):
            if not isinstance(key,list) or len(key)!=2 or key[0]!=f['time'] or not isinstance(key[1],list) or len(key[1])!=3 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>10000 for v in key[1]):raise ValueError('Invalid root motion sample or time')
        if any(v!=0 for v in keys[0][1]):raise ValueError('Root motion begins at the protected rest position; stage initial placement separately')
    if any(t['keys'][0][0]!=0 or t['keys'][-1][0]>last for t in shape_tracks):raise ValueError('Shape tracks must start at zero and remain inside action')
    return doc


def verify_rebind_receipt(receipt, blend, action, collection, armature):
    """Verify exact native reconstruction lineage; do not infer rig readiness from it."""
    from studio_core.types import token
    import re
    h=lambda v:isinstance(v,str) and re.fullmatch(r'[0-9a-f]{64}',v) is not None
    if receipt.get('schema') not in ('studio-native-rebind-receipt/v1','studio-native-garment-receipt/v1') or receipt.get('output_sha256')!=digest(blend) or receipt.get('reopened') is not True or receipt.get('production_approved') is not False or not all(h(receipt.get(k)) for k in ('source_sha256','blender_binary_sha256')):raise ValueError('Native rig receipt does not bind exact reopened output')
    meshes=receipt.get('meshes')
    if not isinstance(meshes,dict) or len(meshes)!=1:raise ValueError('Invalid native rig receipt')
    row=next(iter(meshes.values()))
    if receipt['schema']=='studio-native-garment-receipt/v1':
        garment=row;row=garment.get('rig_adoption',{});cache=row.get('cache',{});first=cache.get('first');last=cache.get('last');fps=cache.get('fps')
        if garment.get('schema')!='studio-native-garment-result/v1' or row.get('schema')!='studio-native-wardrobe-adoption/v1' or not h(row.get('source_rebind_receipt_sha256')) or garment.get('recipe_sha256')!=row.get('recipe_sha256') or type(first)is not int or type(last)is not int or not 1<=last-first<MAX_CACHE_FRAMES or type(fps) not in (int,str) or parse_fps(fps).to_float()<=0 or cache.get('mode') not in ('cloth','corrective') or cache.get('mode')!=garment.get('mode') or type(cache.get('clearance')) not in (int,float) or not 0<cache['clearance']<=.5 or set(cache.get('local_geometry_sha256',{}))!={str(f) for f in range(first,last+1)} or not all(h(v) for v in cache['local_geometry_sha256'].values()) or not isinstance(cache.get('colliders'),list) or not cache['colliders'] or not set(cache['colliders'])<=set(row.get('parts',{})) or cache.get('garment') not in row.get('parts',{}) or cache['garment'] in cache['colliders'] or abs(action['frames'][-1]['time']-float((last-first)/parse_fps(fps).as_fraction()))>1e-7 or cache['mode']=='cloth' and not garment.get('native_simulation_displacement',0)>1e-6:raise ValueError('Invalid exact actor wardrobe cache receipt')
    if row.get('schema') not in ('studio-native-rebind-result/v1','studio-native-wardrobe-adoption/v1') or row.get('collection')!=collection or row.get('armature')!=armature or row.get('action')!=action or row.get('action_sha256')!=token(action) or not h(row.get('recipe_sha256')):raise ValueError('Native rig receipt/action or collection identity differs')
    parts=row.get('parts')
    if parts is not None:
        if not isinstance(parts,dict) or not 1<=len(parts)<=33:raise ValueError('Invalid reconstructed rig mesh set')
        for name,part in parts.items():
            if not isinstance(name,str) or not name or not isinstance(part,dict) or not all(h(part.get(k)) for k in ('geometry_sha256','weights_sha256','before_sha256','after_sha256')) or type(part.get('vertices')) is not int or not 3<=part['vertices']<=200000 or part.get('weight_method') not in ('heat','explicit','rigid','baked_cache') or not isinstance(part.get('pose_geometry_sha256'),dict) or not all(isinstance(k,str) and k.isdigit() and h(v) for k,v in part['pose_geometry_sha256'].items()):raise ValueError('Invalid reconstructed mesh receipt: '+str(name))
            if part['weight_method']=='baked_cache':
                if row.get('cache',{}).get('garment')!=name:raise ValueError('Unexpected baked cache mesh')
            elif not part['pose_geometry_sha256']:raise ValueError('Missing native reconstructed mesh poses')
    return row


def register(name,blend,action,collection,armature,license,author,source,*,sculpt_receipt=None,rebind_receipt=None):
    from production_engine.workspace import reservation
    identifier(name);blend=Path(blend);action=Path(action);validate_action(read(action))
    if blend.suffix.lower()!='.blend' or not blend.is_file() or not all(isinstance(x,str) and x.strip() for x in (collection,armature,license,author,source)):raise ValueError('Blend, collection, armature and rights metadata required')
    if sculpt_receipt is not None and rebind_receipt is not None:raise ValueError('Choose one exact specialist provenance receipt')
    LIB.mkdir(parents=True,exist_ok=True);dest=LIB/name
    with reservation(LIB/('.'+name+'.lock')):
        if dest.exists():raise ValueError('Choose a new versioned rig ID')
        stage=Path(tempfile.mkdtemp(dir=LIB,prefix='.rig-'))
        try:
            shutil.copyfile(blend,stage/'model.blend');shutil.copyfile(action,stage/'action.json');validate_action(read(stage/'action.json'))
            names=['model.blend','action.json']
            if sculpt_receipt is not None:
                from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import validate_receipt
                shutil.copyfile(sculpt_receipt,stage/'sculpt_rig.json');validate_receipt(read(stage/'sculpt_rig.json'),name,read(stage/'action.json'));names.append('sculpt_rig.json')
            if rebind_receipt is not None:
                shutil.copyfile(rebind_receipt,stage/'rebind_receipt.json');verify_rebind_receipt(read(stage/'rebind_receipt.json'),stage/'model.blend',read(stage/'action.json'),collection,armature);names.append('rebind_receipt.json')
            m={'id':name,'collection':collection,'armature':armature,'license':license,'author':author,'source':source,'files':{n:digest(stage/n) for n in names}}
            write(stage/'manifest.json',m);os.rename(stage,dest)
        finally:
            if stage.exists():shutil.rmtree(stage)
    return m


def get(name):
    identifier(name);d=LIB/name;m=read(d/'manifest.json')
    if m.get('schema')==3:
        from visual_asset_engine.construction.publication import verify_directory
        m,r=verify_directory(d,name,'articulated_rig');return d,m,r
    if d.is_symlink() or m['id']!=name or set(m['files']) not in ({'model.blend','action.json'},{'model.blend','action.json','sculpt_rig.json'},{'model.blend','action.json','rebind_receipt.json'}) or set(p.name for p in d.iterdir())!=set(m['files'])|{'manifest.json'}:raise ValueError('Invalid rig registry')
    for n,h in m['files'].items():
        if (d/n).is_symlink() or digest(d/n)!=h:raise ValueError('Rig file changed')
    action=validate_action(read(d/'action.json'))
    if 'sculpt_rig.json' in m['files']:
        from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import validate_receipt
        validate_receipt(read(d/'sculpt_rig.json'),name,action)
    if 'rebind_receipt.json' in m['files']:verify_rebind_receipt(read(d/'rebind_receipt.json'),d/'model.blend',action,m['collection'],m['armature'])
    return d,m,action


def bind(scene,raw):
    if not isinstance(raw,dict):raise ValueError('articulated must map actor IDs to registered rigs')
    actors={a.name:a for a in scene.actors};out={};attached={};used=set()
    for actor,spec in raw.items():
        if actor not in actors or not isinstance(spec,dict):raise ValueError('Invalid articulated actor')
        plugin=rig_plugin(spec)
        if plugin is not None:
            out[actor]=plugin.bind(scene,actors[actor],spec)
            continue
        for key,hint in _ADAPTER_KEYS.items():
            if key in spec:raise ValueError(f"'{key}' actors need their rig adapter: {hint}")
        if set(spec)-{'asset','scale','bounds','ground_mesh','attachments'}:raise ValueError('Invalid articulated actor')
        directory,m,doc=get(spec['asset']);scale=spec.get('scale',1.)
        if m.get('schema')==3:
            from visual_asset_engine.construction.publication import actor_samples
            a=actors[actor];ground=spec.get('ground_mesh',False)
            if set(spec)-{'asset','scale','ground_mesh'} or type(ground) is not bool or type(scale) not in (int,float) or not math.isfinite(scale) or not .01<=scale<=100:raise ValueError('Native collection actor needs supported scale and grounding, not legacy bounds or attachments')
            if any(getattr(a,k,None) for k in ('held','girth_keys','bug_keys','performance','facial_keys')):raise ValueError('Native actor uses authored performance; legacy face/hand overlays are unsupported')
            a.articulated_bounds=actor_samples(doc,scene);a.articulated_scale=scale;a.articulated_ground_mesh=ground
            out[actor]={'asset':spec['asset'],'scale':scale,'files':m['files'],'bounds_source':'native_evaluated_collection'}
            if ground:out[actor]['grounding']='sampled_mesh_minimum'
            continue
        cache=None
        if 'rebind_receipt.json' in m['files']:
            row=verify_rebind_receipt(read(directory/'rebind_receipt.json'),directory/'model.blend',doc,m['collection'],m['armature']);cache=row.get('cache')
        rate=parse_fps(getattr(scene,'production_fps',30)).as_fraction()
        if 'root_motion' in doc and 'bounds' not in spec:raise ValueError('Root-motion actions require current measured articulated bounds')
        if cache and 'root_motion' in doc:raise ValueError('Existing wardrobe cache does not authorize additional root motion')
        frame_count=round(scene.duration*rate)
        if cache and (rate!=parse_fps(cache['fps']).as_fraction() or frame_count!=cache['last']-cache['first']+1):raise ValueError('Wardrobe cache requires its exact local frame clock')
        # Receipt-bound actions cover actual sampled frames, not the exclusive end time.
        needed=float(max(0,frame_count-1)/rate) if 'rebind_receipt.json' in m['files'] else scene.duration
        if not math.isfinite(scale) or not .01<=scale<=100 or doc['frames'][-1]['time']+1e-8<needed:raise ValueError('Action must cover entire beat; valid scale required')
        a=actors[actor]
        ground=spec.get('ground_mesh',False)
        if type(ground) is not bool or ground and 'bounds' not in spec:raise ValueError('Measured mesh grounding requires a valid bounds report')
        if getattr(a,'held',None) or getattr(a,'girth_keys',None) or getattr(a,'bug_keys',None) or getattr(a,'performance',None) or getattr(a,'facial_keys',None):raise ValueError('Articulated proxy cannot use native hand, face or performance overlays')
        out[actor]={'asset':spec['asset'],'scale':scale,'files':m['files']}
        if 'attachments' in spec and 'bounds' not in spec:raise ValueError('Articulated attachments require measured bounds/anchors')
        if 'bounds' in spec:
            from .bounds import validate
            a.articulated_bounds=validate(spec['bounds'],spec['asset'],m['files'],scene.duration)
            a.articulated_scale=scale
            out[actor]['bounds_source']='sampled_articulated_mesh'
            if 'attachments' in spec:
                from .anchors import validate as validate_anchors,attachments
                defs=validate_anchors(spec['bounds'])
                if not {x['bone'] for x in defs.values()}<={b['name'] for b in doc['rig']['bones']}:raise ValueError('Anchor bones differ from registered rig')
                tracks=attachments(spec['attachments'],defs);names={x['prop'] for x in tracks}
                if names&used:raise ValueError('Prop cannot attach to two articulated actors')
                used.update(names);attached[actor]=tracks
            if ground:
                a.articulated_ground_mesh=True
                out[actor]['grounding']='sampled_mesh_minimum'
    if attached:scene.articulated_attachments=attached
    for plugin in list(_RIG_PLUGINS.values()):
        if plugin.finalize is not None:plugin.finalize(scene,out)
    scene.articulated=out


def install(bpy,scene,rigs,data,report=None,**context):
    """Load every bound rig into ``scene``; returns a per-frame visibility updater.

    ``rigs[role]['root']`` (optional) is the host object that carries root motion.
    Hiding any host stand-in geometry is the host renderer's job, not this one.
    """
    result={};plugin_roles={};articulated=data.get('articulated',{})
    for role,s in articulated.items():
        plugin=rig_plugin(s)
        if plugin is not None:
            plugin_roles.setdefault(plugin.key,[]).append(role)
            continue
        for key,hint in _ADAPTER_KEYS.items():
            if key in s:raise ValueError(f"'{key}' actors need their rig adapter: {hint}")
        d,m,doc=get(s['asset'])
        if m['files']!=s['files']:raise ValueError('Rig changed after scene bake')
        if m.get('schema')==3:
            from visual_asset_engine.construction.native_publication import load
            root,objects,measured=load(bpy,d,m,doc,role,parent=rigs.get(role,{}).get('root'),scale=s['scale'])
            root['studio_native_receipt_sha256']=measured['native_receipt_sha256'];root['studio_native_evaluated_frames']=measured['evaluated_frames']
            for o in objects:o['studio_articulated_instance']=role
            if report is not None:report.setdefault('articulated_loaded',{})[role]={'asset_id':s['asset'],'revision':digest(d/'manifest.json'),'files':m['files'],'measured':measured}
            result[role]=objects;continue
        with bpy.data.libraries.load(str(d/'model.blend'),link=False) as (src,dst):
            if m['collection'] not in src.collections:raise ValueError('Rig collection missing')
            dst.collections=[m['collection']]
        coll=dst.collections[0];scene.collection.children.link(coll);objects=list(coll.all_objects)
        arm=[o for o in objects if o.type=='ARMATURE' and (o.name==m['armature'] or o.name.rsplit('.',1)[0]==m['armature'])]
        if len(arm)!=1:raise ValueError('Ambiguous or absent rig armature')
        arm=arm[0]
        cache=None
        if 'sculpt_rig.json' in m['files']:
            from visual_asset_engine.modeling.sculpt_pipeline.rig_contract import verify_loaded
            measured=verify_loaded(bpy,objects,arm,read(d/'sculpt_rig.json'))
        elif 'rebind_receipt.json' in m['files']:
            from .foundation_native import capture
            from studio_core.types import token
            row=verify_rebind_receipt(read(d/'rebind_receipt.json'),d/'model.blend',doc,m['collection'],m['armature']);parts=row.get('parts',{});cache=row.get('cache')
            # Older single-mesh receipts have no per-part geometry fingerprints.
            if parts:
                meshes=[o for o in objects if o.type=='MESH'];matched=set()
                for name,part in parts.items():
                    matches=[o for o in meshes if o.get('studio_rebind_part')==name]
                    if len(matches)!=1 or matches[0] in matched:raise ValueError('Reconstructed rig mesh identity differs: '+name)
                    obj=matches[0];matched.add(obj);snap=capture(obj)
                    if snap['geometry_sha256']!=part['geometry_sha256'] or token(snap['weights'])!=part['weights_sha256']:raise ValueError('Reconstructed rig geometry or weights differ: '+name)
                if matched!=set(meshes):raise ValueError('Unexpected reconstructed rig meshes')
            measured={'mesh_count':sum(o.type=='MESH' for o in objects),'rebind_receipt_sha256':m['files']['rebind_receipt.json']}
        else:measured={'mesh_count':sum(o.type=='MESH' for o in objects)}
        if report is not None:
            report.setdefault('articulated_loaded',{})[role]={'asset_id':s['asset'],'revision':digest(d/'manifest.json'),'files':m['files'],'measured':measured}
        if not any(o.type=='MESH' and any(mod.type=='ARMATURE' and mod.object==arm for mod in o.modifiers) for o in objects):raise ValueError('Rig has no skinned mesh')
        if any(o.type not in ('MESH','ARMATURE','EMPTY') or (o.parent and o.parent not in objects) or o.library is not None for o in objects):raise ValueError('Rig collection must be self-contained mesh/armature/empty objects')
        if any(o.constraints for o in objects) or any(b.constraints for b in arm.pose.bones):raise ValueError('Bake or remove source rig constraints before native import')
        for o in objects:
            if o.type=='MESH':
                for mat in o.data.materials:
                    if mat and mat.use_nodes:
                        for node in mat.node_tree.nodes:
                            if node.type=='TEX_IMAGE' and node.image and node.image.source=='FILE' and not node.image.packed_file:raise ValueError('Pack external image textures into the source BLEND')
        if any(o.animation_data and o.animation_data.drivers for o in objects):raise ValueError('Remove source object drivers before importing rig')
        for b in doc['rig']['bones']:
            bone=arm.data.bones.get(b['name'])
            if bone is None or (bone.parent.name if bone.parent else None)!=b.get('parent'):raise ValueError('Rig hierarchy differs')
            R=bone.matrix_local.to_3x3().normalized()
            if max(abs(R[i][j]-b['rest_rotation'][i][j]) for i in range(3) for j in range(3))>1e-4:raise ValueError('Rig orientation differs')
        anchor=bpy.data.objects.new(role+'_articulated_root',None);scene.collection.objects.link(anchor);anchor.parent=rigs.get(role,{}).get('root');anchor.scale=(s['scale'],)*3
        for o in objects:
            o.animation_data_clear()
            if o.type=='MESH' and o.data.shape_keys:
                sk=o.data.shape_keys
                if sk.animation_data and sk.animation_data.drivers:raise ValueError('Remove source shape-key drivers')
                sk.animation_data_clear()
                for key in sk.key_blocks:
                    if key!=sk.reference_key:key.value=0
            if o.parent is None:o.parent=anchor
        from .action_application import apply,verify_root_motion
        rate=float(parse_fps(data['fps']).as_fraction())
        apply(arm,doc,rate)
        root_proof=verify_root_motion(bpy,scene,arm,doc,rate)
        if root_proof is not None:measured['root_motion']=root_proof
        for track in doc.get('shape_tracks',[]):
            matches=[o for o in objects if o.type=='MESH' and (o.get('studio_rebind_part')==track['object'] if 'rebind_receipt.json' in m['files'] and o.get('studio_rebind_part') else (o.name==track['object'] or o.name.rsplit('.',1)[0]==track['object']))]
            if len(matches)!=1 or not matches[0].data.shape_keys:raise ValueError('Facial mesh mapping missing or ambiguous')
            keys=matches[0].data.shape_keys;key=keys.key_blocks.get(track['shape'])
            if key is None or key==keys.reference_key:raise ValueError('Facial shape key not found')
            if keys.animation_data and keys.animation_data.drivers:raise ValueError('Remove source shape-key drivers')
            for t,value in track['keys']:
                key.value=value;key.keyframe_insert('value',frame=1+t*rate)
        if cache:
            # Cache tracks are integer-frame shape interpolation, not facial easing.
            target=next(o for o in objects if o.get('studio_rebind_part')==cache['garment']);action=target.data.shape_keys.animation_data.action
            try:curves=action.fcurves
            except AttributeError:curves=[fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
            for fc in curves:
                for k in fc.keyframe_points:k.interpolation='LINEAR'
            from .native_garment import verify_actor_cache
            measured['wardrobe_cache']=verify_actor_cache(bpy,scene,objects,cache,data,role,s['scale'])
        for o in objects:o['studio_articulated_instance']=role
        result[role]=objects
    updaters=[]
    for key,roles in plugin_roles.items():
        plugin=_RIG_PLUGINS[key]
        if plugin.install is not None:
            fn=plugin.install(bpy,scene,rigs,data,report,roles=roles,**context)
            if fn is not None:updaters.append(fn)
    def update(fr):
        for role,objects in result.items():
            visible=fr['actors'][role].get('vis',True)
            for o in objects:o.hide_render=not visible or bool(o.get('studio_hidden_helper'))
        for fn in updaters:fn(fr)
    return update
