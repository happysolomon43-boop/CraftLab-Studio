"""Integrity-bound evaluated mesh sequences from Blender or authored simulation.
Each frame may have different topology. Publication is independent of live simulation.

Playback streams a hash-pinned Alembic copy made by :func:`pin_binary`. A sequence
that was never pinned still plays through the legacy per-frame JSON swap, which is
kept read-only for older projects.
"""
import math, os, shutil, tempfile
from pathlib import Path
from reference_engine.common import ROOT,identifier,read,write,digest
from .metric import clock,fps_value
LIB=ROOT/'assets'/'simulation_library'
MAX_VERTICES=150000
MAX_TRIANGLES=300000
MAX_BYTES=512*1024*1024


def validate_frame(frame):
    vertices=frame['vertices'];faces=frame['triangles']
    if not isinstance(vertices,list) or not isinstance(faces,list) or len(vertices)>MAX_VERTICES or len(faces)>MAX_TRIANGLES:raise ValueError('Simulation mesh exceeds frame limits')
    if bool(vertices)!=bool(faces):raise ValueError('A simulation frame must contain both vertices and triangles or be empty')
    if any(len(v)!=3 or any(type(x) not in (int,float) or not math.isfinite(x) or abs(x)>10000 for x in v) for v in vertices):raise ValueError('Invalid simulation vertex')
    if any(len(f)!=3 or len(set(f))!=3 or any(type(x) is not int or not 0<=x<len(vertices) for x in f) for f in faces):raise ValueError('Invalid simulation triangle')
    return frame


def _stored_fps(value):
    """Caches keep whole rates as ints and NTSC rates as ``"num/den"`` strings."""
    if type(value) not in (int,str) or value!=fps_value(value) or clock(value).rate>120:raise ValueError('Invalid simulation frame rate')
    return value


def register(name,directory,license,author,source):
    from production_engine.workspace import reservation
    identifier(name);src=Path(directory).resolve();manifest_path=src/'sequence.json'
    if manifest_path.is_symlink():raise ValueError('Simulation sequence manifest cannot be a symlink')
    manifest_hash=digest(manifest_path);doc=read(manifest_path);fps=_stored_fps(doc['fps']);files=doc['frames']
    if doc.get('schema')!='evaluated-mesh-sequence/v1' or not isinstance(files,list) or not 1<=len(files)<=3600 or not all(isinstance(x,str) and x.strip() for x in (license,author,source)):raise ValueError('Invalid simulation sequence or rights metadata')
    LIB.mkdir(parents=True,exist_ok=True);dest=LIB/name
    with reservation(LIB/('.'+name+'.lock')):
        if dest.exists():raise ValueError('Use unused versioned simulation asset ID')
        stage=Path(tempfile.mkdtemp(dir=LIB,prefix='.sequence-'));hashes={};total=0
        try:
            for i,entry in enumerate(files):
                filename=f'{i+1:06d}.json';path=src/filename
                if entry.get('file')!=filename or path.is_symlink() or not path.is_file():raise ValueError('Simulation frame list is not contiguous')
                total+=path.stat().st_size
                if total>MAX_BYTES:raise ValueError('Simulation cache exceeds 512 MiB')
                shutil.copyfile(path,stage/filename);h=digest(stage/filename)
                if h!=entry['sha256']:raise ValueError('Simulation source changed or hash mismatched')
                validate_frame(read(stage/filename));hashes[filename]=h
            if digest(manifest_path)!=manifest_hash:raise ValueError('Simulation sequence manifest changed during registration')
            m={'schema':'simulation-cache/v1','id':name,'fps':fps,'frame_count':len(files),'license':license,'author':author,'source':source,'files':hashes,'source_evidence':doc.get('source_evidence',{})};write(stage/'manifest.json',m);os.rename(stage,dest)
        finally:
            if stage.exists():shutil.rmtree(stage)
    return m


def get(name,verify=True):
    identifier(name);d=LIB/name;m=read(d/'manifest.json')
    if d.is_symlink() or m.get('schema')!='simulation-cache/v1' or m['id']!=name or _stored_fps(m['fps'])!=m['fps'] or type(m['frame_count']) is not int or not 1<=m['frame_count']<=3600:raise ValueError('Invalid simulation asset')
    expected={f'{i+1:06d}.json' for i in range(m['frame_count'])}
    if set(m['files'])!=expected or set(p.name for p in d.iterdir())!=expected|{'manifest.json'}:raise ValueError('Simulation sequence file inventory changed')
    if verify:
        for n,h in m['files'].items():
            if (d/n).is_symlink() or digest(d/n)!=h:raise ValueError('Simulation frame hash mismatch')
    return d,m


def frame_at(directory,manifest,index):
    if type(index) is not int or not 0<=index<manifest['frame_count']:raise ValueError('Simulation index out of bounds')
    n=f'{index+1:06d}.json';p=directory/n
    if p.is_symlink() or digest(p)!=manifest['files'][n]:raise ValueError('Simulation frame changed during rendering')
    return validate_frame(read(p))


def binary_dir(name):
    """Beside the library, never inside a sequence: its file inventory is closed."""
    identifier(name)
    return LIB/'.binary'/name


def binary(name):
    """``(abc path, sha256)`` of the pinned binary copy, ``None`` if never pinned; stale or damaged raises."""
    from .alembic_cache import verify_receipt
    folder=binary_dir(name)
    if not folder.exists():return None
    record=read(folder/'receipt.json')
    if record.get('source_manifest_sha256')!=digest(LIB/name/'manifest.json'):raise ValueError('Binary simulation cache was made from a different sequence')
    return verify_receipt(folder,record),record['sha256']


def pin_binary(bpy,name):
    """Write sequence ``name`` as one proven Alembic file plus its receipt (inside Blender)."""
    from production_engine.workspace import reservation
    from studio_core.io import write_json_atomic
    from .alembic_cache import export_alembic
    get(name)
    folder=binary_dir(name);folder.parent.mkdir(parents=True,exist_ok=True)
    with reservation(folder.parent/('.'+name+'.lock')):
        found=binary(name)
        if found is None:
            stage=Path(tempfile.mkdtemp(dir=folder.parent,prefix='.pin-'))
            try:
                record=export_alembic(bpy,name,stage/(name+'.abc'));write_json_atomic(stage/'receipt.json',record);os.rename(stage,folder)
            finally:
                if stage.exists():shutil.rmtree(stage)
            found=binary(name)
    path,sha=found
    return {'asset':name,'file':str(path),'sha256':sha}


def compile_entry(spec,frames,fps):
    d,m=get(spec['asset'])
    # Exact clock: do not silently interpolate changing topology or loop a short simulation.
    start=spec.get('start_frame',0)
    if type(start) is not int or start<0 or type(frames) is not int or frames<1 or clock(m['fps']).rate!=clock(fps).rate or m['frame_count']<start+frames:raise ValueError('Simulation cache must cover the requested source range at the exact beat frame rate')
    entry={**spec,'manifest_sha256':digest(d/'manifest.json'),'frame_count':frames}
    pinned=binary(spec['asset'])
    if pinned:entry['binary_sha256']=pinned[1]
    return entry


def _stream(bpy,scene,c,mat,path):
    """One object whose geometry Blender reads from the Alembic file as frames change."""
    before=set(bpy.data.objects);files=set(bpy.data.cache_files)
    if 'FINISHED' not in bpy.ops.wm.alembic_import(filepath=str(path),as_background_job=False,set_frame_range=False,scale=1.0):raise ValueError('Alembic import failed')
    made=set(bpy.data.objects)-before;meshes=[o for o in made if o.type=='MESH']
    if len(meshes)!=1:raise ValueError('Binary simulation cache must hold exactly one mesh')
    obj=meshes[0];world=obj.matrix_world.copy();obj.parent=None;obj.matrix_world=world
    for other in made-{obj}:bpy.data.objects.remove(other,do_unlink=True)
    for collection in list(obj.users_collection):collection.objects.unlink(obj)
    scene.collection.objects.link(obj)
    obj.name=c['name'];obj.location=c['pos'];obj.scale=(c['scale'],)*3;obj.rotation_mode='XYZ';obj.rotation_euler=(0,0,math.radians(c['yaw']))
    # Scene frame 1 shows the first requested source frame.
    for cache_file in set(bpy.data.cache_files)-files:cache_file.frame_offset=-c.get('start_frame',0)
    obj.data.materials.clear();obj.data.materials.append(mat)
    # The importer infers shading from normals; the authored flag decides instead.
    tree=bpy.data.node_groups.new(c['name']+'_shading','GeometryNodeTree')
    for side in ('INPUT','OUTPUT'):tree.interface.new_socket('Geometry',in_out=side,socket_type='NodeSocketGeometry')
    source=tree.nodes.new('NodeGroupInput');shade=tree.nodes.new('GeometryNodeSetShadeSmooth');sink=tree.nodes.new('NodeGroupOutput')
    shade.inputs['Shade Smooth'].default_value=bool(c.get('smooth',False))
    tree.links.new(source.outputs[0],shade.inputs['Geometry']);tree.links.new(shade.outputs[0],sink.inputs[0])
    obj.modifiers.new('studio_shading','NODES').node_group=tree
    return obj


def install(bpy,scene,caches):
    records=[];last_index={}
    for c in caches:
        d,m=get(c['asset'],verify=False)
        if digest(d/'manifest.json')!=c['manifest_sha256']:raise ValueError('Simulation cache changed after native bake')
        mat=bpy.data.materials.new(c['name']+'_surface');mat.diffuse_color=(*c['color'],1);mat.use_nodes=True;bs=mat.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*c['color'],1);bs.inputs['Roughness'].default_value=c['roughness'];bs.inputs['Transmission Weight'].default_value=c.get('transmission',0);bs.inputs['IOR'].default_value=c.get('ior',1.45)
        if c.get('binary_sha256'):
            pinned=binary(c['asset'])
            if not pinned or pinned[1]!=c['binary_sha256']:raise ValueError('Binary simulation cache changed after native bake')
            _stream(bpy,scene,c,mat,pinned[0]);continue
        mesh=bpy.data.meshes.new(c['name']+'_mesh');obj=bpy.data.objects.new(c['name'],mesh);scene.collection.objects.link(obj);obj.location=c['pos'];obj.scale=(c['scale'],)*3;obj.rotation_euler=(0,0,math.radians(c['yaw']));records.append((obj,mat,d,m,c))
    def update(frame):
        for obj,mat,d,m,c in records:
            i=max(0,min(c['frame_count']-1,frame-1))
            if last_index.get(c['name'])==i:continue
            f=frame_at(d,m,c.get('start_frame',0)+i);old=obj.data;mesh=bpy.data.meshes.new(c['name']+'_mesh');mesh.from_pydata(f['vertices'],[],f['triangles']);mesh.update();mesh.materials.append(mat)
            if c.get('smooth',False) and len(mesh.polygons):mesh.polygons.foreach_set('use_smooth',[True]*len(mesh.polygons))
            obj.data=mesh
            if old.users==0:bpy.data.meshes.remove(old)
            obj.hide_render=not f['triangles'];last_index[c['name']]=i
    return update
