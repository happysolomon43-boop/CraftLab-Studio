"""Self-contained production GLB validation; no executable or external resource imports."""
import json
import struct
from pathlib import Path


MAX_GLB_BYTES = 128 * 1024 * 1024


def _read_glb(path):
    with Path(path).open('rb') as stream:
        data = stream.read(MAX_GLB_BYTES + 1)
    if len(data) > MAX_GLB_BYTES:
        raise ValueError('Invalid GLB size')
    return data


def inspect_glb(path):
    return _inspect_glb(_read_glb(path))


def _inspect_glb(data):
    if len(data)<20 or len(data)>MAX_GLB_BYTES:raise ValueError('Invalid GLB size')
    magic,version,length=struct.unpack_from('<4sII',data)
    if magic!=b'glTF' or version!=2 or length!=len(data):raise ValueError('Invalid GLB header')
    off=12;chunks={}
    while off<len(data):
        if off+8>len(data):raise ValueError('Truncated GLB chunk')
        n,kind=struct.unpack_from('<I4s',data,off);off+=8
        if n%4 or off+n>len(data) or kind in chunks:raise ValueError('Invalid GLB chunk')
        chunks[kind]=memoryview(data)[off:off+n];off+=n
    if list(chunks)!=[b'JSON',b'BIN\0']:raise ValueError('Expected self-contained JSON and BIN GLB')
    def invalid(x):raise ValueError('Nonfinite GLB JSON number')
    d=json.loads(bytes(chunks[b'JSON']),parse_constant=invalid)
    if not isinstance(d,dict) or d.get('asset',{}).get('version')!='2.0' or d.get('animations') or d.get('skins'):raise ValueError('Expected static glTF 2 geometry')
    buffers=d.get('buffers',[]);views=d.get('bufferViews',[]);nodes=d.get('nodes',[]);meshes=d.get('meshes',[])
    if len(buffers)!=1 or 'uri' in buffers[0] or type(buffers[0].get('byteLength')) is not int or not 0<buffers[0]['byteLength']<=len(chunks[b'BIN\0']) or not nodes or not meshes or len(nodes)>10000:raise ValueError('Invalid GLB geometry or external buffer')
    for v in views:
        offset=v.get('byteOffset',0);size=v.get('byteLength')
        if v.get('buffer')!=0 or type(offset) is not int or type(size) is not int or offset<0 or size<0 or offset+size>buffers[0]['byteLength']:raise ValueError('Invalid GLB buffer view')
    for im in d.get('images',[]):
        if 'uri' in im or type(im.get('bufferView')) is not int or not 0<=im['bufferView']<len(views):raise ValueError('External or invalid GLB image')
    if d.get('extensionsRequired'):raise ValueError('Required glTF extensions are not supported by the production import contract')
    names={};parents={}
    for i,node in enumerate(nodes):
        name=node.get('name')
        if name is not None:
            if not isinstance(name,str):raise ValueError('Invalid GLB node name')
            names.setdefault(name,[]).append(i)
        if 'mesh' in node and (type(node['mesh']) is not int or not 0<=node['mesh']<len(meshes)):raise ValueError('Invalid GLB mesh index')
        for c in node.get('children',[]):
            if type(c) is not int or not 0<=c<len(nodes) or c in parents or c==i:raise ValueError('Invalid GLB hierarchy')
            parents[c]=i
    checked = set()
    for node in parents:
        chain = set()
        while node in parents and node not in checked:
            if node in chain:
                raise ValueError('Cyclic GLB hierarchy')
            chain.add(node)
            node = parents[node]
        checked.update(chain)
    return {'leaf_mesh_names':sorted(name for name,ids in names.items() if len(ids)==1 and 'mesh' in nodes[ids[0]] and not nodes[ids[0]].get('children')),'nodes':len(nodes),'meshes':len(meshes),'materials':len(d.get('materials',[]))}


def tag_components(path):
    """Embed stable component identifiers in glTF extras for Blender's native importer."""
    path=Path(path);data=_read_glb(path);info=_inspect_glb(data)
    n=struct.unpack_from('<I',data,12)[0];doc=json.loads(data[20:20+n]);tail=data[20+n:]
    for node in doc['nodes']:
        if node.get('name') in info['leaf_mesh_names']:
            extras=node.setdefault('extras',{})
            if not isinstance(extras,dict):raise ValueError('Invalid GLB node extras')
            extras['studio_component_id']=node['name']
    raw=json.dumps(doc,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8');raw+=b' '*(-len(raw)%4)
    tagged=struct.pack('<4sII',b'glTF',2,20+len(raw)+len(tail))+struct.pack('<I4s',len(raw),b'JSON')+raw+tail
    result=_inspect_glb(tagged)
    path.write_bytes(tagged)
    return result
