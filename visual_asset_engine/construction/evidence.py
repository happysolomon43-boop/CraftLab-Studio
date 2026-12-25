"""Native construction receipts; these are not artistic or production approvals."""
import struct,zlib
from .contracts import *
def png_ok(p):
    # Structural integrity, not pixel inspection. Bound the dimensions and file size.
    require(0<p.stat().st_size<=128*1024*1024,'PNG exceeds size budget')
    with p.open('rb') as f:
        require(f.read(8)==b'\x89PNG\r\n\x1a\n','Invalid PNG signature');dims=None;data=False
        while True:
            h=f.read(8);require(len(h)==8,'Truncated PNG');length,kind=struct.unpack('>I4s',h);require(length<=128*1024*1024,'PNG chunk exceeds budget');payload=f.read(length);crc=f.read(4);require(len(payload)==length and len(crc)==4 and zlib.crc32(kind+payload)&0xffffffff==struct.unpack('>I',crc)[0],'PNG chunk CRC mismatch')
            if dims is None:
                require(kind==b'IHDR' and length==13,'PNG must start with IHDR');dims=list(struct.unpack('>II',payload[:8]));require(all(0<x<=32768 for x in dims),'Invalid PNG dimensions')
            elif kind==b'IHDR':raise ValueError('Duplicate PNG IHDR')
            if kind==b'IDAT':data=data or bool(length)
            if kind==b'IEND':require(data and length==0 and not f.read(1),'Invalid PNG ending');return dims


def glb_ok(p):
    from visual_asset_engine.modeling.construction_donors import read_glb
    read_glb(p)


def validate_output(out,stage,outputs=None,prefix=''):
    with file(out,'model.blend').open('rb') as stream:require(stream.read(7)==b'BLENDER','Missing native Blender file header')
    names=['model.blend','geometry.json','reopened.json','native_receipt.json','views.json','clay_sheet.png'];
    if STAGES.index(stage)>=STAGES.index('surface'):names.append('shaded_sheet.png')
    for n in names:require((out/n).is_file() and (out/n).stat().st_size>0 and (outputs is None or prefix+n in outputs),'Incomplete native output '+n)
    before,after,receipt=[read(out/n) for n in ('geometry.json','reopened.json','native_receipt.json')];require(before['summary']['errors']==after['summary']['errors']==0 and before['geometry']['geometry_sha256']==after['geometry']['geometry_sha256']==receipt['geometry_sha256'] and receipt['stage']==stage,'Native report mismatch or failure');require(before['content']==after['content'] and before['rigs']==after['rigs'] and before.get('motion')==after.get('motion') and before.get('relations')==after.get('relations') and before.get('boxes')==after.get('boxes') and before.get('donors')==after.get('donors') and before.get('spans')==after.get('spans') and before.get('dialogue')==after.get('dialogue') and before.get('channels')==after.get('channels') and before.get('verify')==after.get('verify'),'Reopened content/rig/relationships differ');v=read(out/'views.json');require(v and receipt['views']==v,'View receipt mismatch')
    for row in v.values():
        n=row['file'];require(Path(n).name==n and (outputs is None or prefix+n in outputs),'Unregistered view');require(png_ok(file(out,n))==row['size'],'View dimensions differ');require(all(l['within_tolerance'] for l in row['landmarks']),'Failed landmark')
    for n in names:
        if n.endswith('.png'):png_ok(out/n)
    if receipt.get('export_glb'):glb_ok(file(out,'model.glb'));require(outputs is None or prefix+'model.glb' in outputs,'Unregistered GLB')
    if receipt.get('sequence'):
        seq=read(file(out,'sequence.json'));require(seq==receipt['sequence'],'Sequence receipt mismatch');require(outputs is None or prefix+'sequence.json' in outputs,'Unregistered sequence receipt');expected=list(range(seq['start'],seq['end']+1));require([x['frame'] for x in seq['frames']]==expected,'Sequence clock gaps')
        for x in seq['frames']:
            name=f'frames/frame_{x["frame"]:06d}.png';require(x['file']==name and (outputs is None or prefix+name in outputs),'Unregistered frame');p=file(out,name);png_ok(p);require(sha(p)==x['sha256'],'Frame bytes changed')
    return receipt


