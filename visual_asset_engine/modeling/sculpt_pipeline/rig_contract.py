"""Explicit geometry, skinning, shape and attachment contracts for sculpted rigs.
The Blender adapter is the only writer of native rig sources. Pure checks do not
claim Blender deformation acceptance.
"""
import math
from studio_core.types import token
from reference_engine.common import identifier, read, digest
from visual_asset_engine.modeling.sculpt_pipeline.native_edit import geometry
from visual_asset_engine.modeling.sculpt_pipeline.recipe import evaluate, vector, topology


def evaluate_recipe(spec):
    required={'asset','sculpt','bones','weights','poses','shapes','attachments','color','index_topology'}
    if not isinstance(spec,dict) or not required<=set(spec) or set(spec)-required-{'base_rig','base_revision'} or ('base_rig' in spec)!=('base_revision' in spec):raise ValueError('Invalid sculpted rig recipe')
    name=identifier(spec['asset']);g,sculpt=evaluate(spec['sculpt']);g=geometry(g)
    if spec['sculpt']['asset']!=name:raise ValueError('Rig and sculpt asset identities differ')
    if spec['sculpt']['studs_per_unit']!=1:raise ValueError('Rig source must use one stud per Blender unit')
    if spec['sculpt'].get('base_asset'):raise ValueError('Use a new fully specified rig revision; prop base_asset is not a rig migration')
    if spec['index_topology']!=topology(g['vertices'],g['faces']):raise ValueError('Index-addressed rig data requires the current ordered topology fingerprint')
    if 'base_rig' in spec:
        identifier(spec['base_rig'])
        if not isinstance(spec['base_revision'],str) or len(spec['base_revision'])!=64:raise ValueError('Explicit base rig revision required')
    if g['uvs'] is None:raise ValueError('Sculpted rig requires explicitly authored UV coordinates')
    bones=spec['bones'];names=set()
    if not isinstance(bones,list) or not 1<=len(bones)<=128:raise ValueError('Invalid rig bone count')
    for b in bones:
        if set(b)!={'name','parent','head','tail'}:raise ValueError('Invalid bone definition')
        n=identifier(b['name']);p=b['parent'];h=vector(b['head']);t=vector(b['tail'])
        if n in names or (p is not None and p not in names) or math.dist(h,t)<1e-5:raise ValueError('Invalid ordered skeleton')
        names.add(n)
    if sum(b['parent'] is None for b in bones)!=1:raise ValueError('Exactly one skeleton root required')
    weights=spec['weights']
    if not isinstance(weights,list) or len(weights)!=len(g['vertices']):raise ValueError('Weights must cover current topology')
    for row in weights:
        if not isinstance(row,dict) or not 1<=len(row)<=4 or not set(row)<=names or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<v<=1 for v in row.values()) or abs(sum(row.values())-1)>1e-6:raise ValueError('Every vertex needs normalized known-bone weights')
    if set().union(*(set(w) for w in weights))!=names:raise ValueError('Unused deform bone')
    shapes=spec['shapes'];attachments=spec['attachments']
    if not isinstance(shapes,dict) or len(shapes)>32 or not isinstance(attachments,dict) or len(attachments)>64:raise ValueError('Invalid rig shape/attachment budget')
    for n,delta in shapes.items():
        identifier(n)
        if not isinstance(delta,list) or len(delta)!=len(g['vertices']):raise ValueError('Shape indices do not match current topology')
        [vector(v) for v in delta]
    for n,a in attachments.items():
        identifier(n)
        if not isinstance(a,dict) or set(a)!={'bone','position'} or a['bone'] not in names:raise ValueError('Attachment requires known bone')
        vector(a['position'])
    poses=spec['poses'];last=-1
    if not isinstance(poses,list) or not 2<=len(poses)<=1000:raise ValueError('Require multiple poses')
    for p in poses:
        if set(p)!={'time','rotations','shapes'} or type(p['time']) not in (int,float) or not math.isfinite(p['time']) or not last<p['time']<=3600 or set(p['rotations'])!=names or set(p['shapes'])!=set(shapes):raise ValueError('Invalid complete pose')
        for q in p['rotations'].values():
            if not isinstance(q,list) or len(q)!=4 or any(type(x) not in (int,float) or not math.isfinite(x) for x in q) or abs(sum(x*x for x in q)-1)>1e-5:raise ValueError('Invalid pose quaternion')
        if any(type(x) not in (int,float) or not 0<=x<=1 for x in p['shapes'].values()):raise ValueError('Invalid pose shape weight')
        last=p['time']
    if poses[0]['time']!=0 or all(p['rotations']==poses[0]['rotations'] and p['shapes']==poses[0]['shapes'] for p in poses):raise ValueError('Animated rig must change pose')
    color=spec['color']
    if not isinstance(color,list) or len(color)!=3 or any(type(x) not in (int,float) or not 0<=x<=1 for x in color):raise ValueError('Invalid rig color')
    return g,{'schema':'studio-sculpted-rig/v1','asset':name,'recipe_sha256':token(spec),'geometry_sha256':token(g),'ordered_topology':topology(g['vertices'],g['faces']),'sculpt':sculpt,'weight_sha256':token(weights),'shape_sha256':token(shapes),'attachment_sha256':token(attachments),'bones':len(bones),'vertices':len(g['vertices'])}


def validate_base(spec):
    if 'base_rig' not in spec:return
    from rigging_engine.native_armature import get
    d,m,_=get(spec['base_rig'])
    if 'sculpt_rig.json' not in m['files'] or digest(d/'manifest.json')!=spec['base_revision']:raise ValueError('Rig migration must name the exact authored base revision')
    previous=read(d/'sculpt_rig.json')['recipe'];old,old_e=evaluate_recipe(previous);new,new_e=evaluate_recipe(spec)
    if spec['sculpt']['logical_id']!=previous['sculpt']['logical_id'] or spec['sculpt']['revision']<=previous['sculpt']['revision']:raise ValueError('Rig migration must publish a later logical revision')
    if old_e['ordered_topology']!=new_e['ordered_topology']:
        if old_e['weight_sha256']==new_e['weight_sha256']:raise ValueError('Topology changed; stale weights must be reauthored')
        if previous['shapes'] and old_e['shape_sha256']==new_e['shape_sha256']:raise ValueError('Topology changed; stale corrective shapes must be reauthored')
        if old['uvs']==new['uvs']:raise ValueError('Topology changed; stale vertex UVs must be reauthored')


def validate_receipt(doc,asset,action):
    if not isinstance(doc,dict) or set(doc)!={'recipe','evidence','samples'}:raise ValueError('Invalid sculpted rig receipt')
    g,e=evaluate_recipe(doc['recipe'])
    if doc['recipe']['asset']!=asset or doc['evidence']!=e:raise ValueError('Sculpted rig evidence mismatch')
    samples=doc['samples'];poses=doc['recipe']['poses']
    if not isinstance(samples,list) or len(samples)!=len(poses):raise ValueError('Missing evaluated rig samples')
    for p,s in zip(poses,samples):
        if set(s)!={'time','vertices'} or s['time']!=p['time'] or len(s['vertices'])!=len(g['vertices']):raise ValueError('Evaluated rig topology mismatch')
        [vector(v) for v in s['vertices']]
    displacement=max(math.dist(a,b) for s in samples[1:] for a,b in zip(samples[0]['vertices'],s['vertices']))
    if displacement<=1e-5:raise ValueError('Sculpted rig did not deform')
    if [b['name'] for b in action['rig']['bones']]!=[b['name'] for b in doc['recipe']['bones']] or len(action['frames'])!=len(poses):raise ValueError('Sculpted rig action does not match recipe')
    for p,f in zip(poses,action['frames']):
        if p['time']!=f['time'] or p['rotations']!=f['rotation_quaternions']:raise ValueError('Rig action differs from sampled pose')
    expected=[{'object':'StudioSculptMesh','shape':n,'keys':[[p['time'],p['shapes'][n]] for p in poses]} for n in doc['recipe']['shapes']]
    if action.get('shape_tracks',[])!=expected:raise ValueError('Shape action differs from sampled pose')
    return {'max_pose_displacement':displacement,'topology':e['ordered_topology']}


def verify_loaded(bpy,objects,arm,receipt):
    """Check geometry, hierarchy, skinning, shape data and attachments on actual loaded objects."""
    spec=receipt['recipe'];g,_=evaluate_recipe(spec)
    meshes=[o for o in objects if o.type=='MESH']
    if len(meshes)!=1:raise ValueError('Expected one authored skinned mesh')
    obj=meshes[0];m=obj.data;m.calc_loop_triangles()
    if [list(t.vertices) for t in m.loop_triangles]!=g['faces'] or len(m.vertices)!=len(g['vertices']) or any(math.dist(v.co,p)>1e-5 for v,p in zip(m.vertices,g['vertices'])):raise ValueError('Loaded sculpt geometry mismatch')
    if not m.uv_layers.active:raise ValueError('Loaded sculpt UVs missing')
    if any(math.dist(m.uv_layers.active.data[l.index].uv,g['uvs'][l.vertex_index])>1e-5 for l in m.loops):raise ValueError('Loaded sculpt UVs changed')
    for v,expected in zip(m.vertices,spec['weights']):
        actual={obj.vertex_groups[x.group].name:x.weight for x in v.groups if x.weight>0}
        if set(actual)!=set(expected) or any(abs(actual[n]-expected[n])>1e-5 for n in expected):raise ValueError('Loaded sculpt weights changed')
    keys=m.shape_keys
    actual_shapes={k.name for k in keys.key_blocks if k!=keys.reference_key} if keys else set()
    if actual_shapes!=set(spec['shapes']):raise ValueError('Loaded shape keys changed')
    for n,delta in spec['shapes'].items():
        if any(math.dist(v.co,[p[i]+d[i] for i in range(3)])>1e-5 for v,p,d in zip(keys.key_blocks[n].data,g['vertices'],delta)):raise ValueError('Loaded corrective shape changed')
    for b in spec['bones']:
        bone=arm.data.bones.get(b['name'])
        if bone is None or math.dist(bone.head_local,b['head'])>1e-5 or math.dist(bone.tail_local,b['tail'])>1e-5:raise ValueError('Loaded bone dimensions changed')
    empties=[o for o in objects if o.type=='EMPTY']
    if len(empties)!=len(spec['attachments']):raise ValueError('Loaded attachment count changed')
    for name,a in spec['attachments'].items():
        matches=[o for o in empties if o.get('studio_attachment')==name]
        if len(matches)!=1 or matches[0].parent!=arm or matches[0].parent_type!='BONE' or matches[0].parent_bone!=a['bone'] or math.dist(matches[0].location,a['position'])>1e-5:raise ValueError('Loaded rig attachment changed')
    return {'mesh':obj.name,'vertices':len(m.vertices),'triangles':len(m.loop_triangles),'bones':len(arm.data.bones),'geometry_sha256':receipt['evidence']['geometry_sha256']}
