"""Canonical graphical streams and bounded recoverable image resources."""
import copy
import hashlib
import os
import tempfile
from pathlib import Path
from .contracts import *
from reference_engine.common import read,digest

def enabled(definition):
    return definition.get('delivery')=='stream'

def frame_artwork(spec,surface,frame,program=None):
    from .behavior import Program
    from .layout import expand
    p=program or Program(spec['programs'][surface])
    art=copy.deepcopy(spec['artworks'][spec['surfaces'][surface]['artwork']])
    art['data']={**art.get('data',{}),**p.at(frame)['data']}
    return expand(art)

def frame_name(frame):
    return f'frame_{frame:04d}'

def validate_wording(spec,surface,art):
    name=spec['surfaces'][surface]['artwork']
    layers=art['layers']
    for row in spec.get('information',{}).get('protected_content',[]):
        if row['artwork']!=name:continue
        found=[l for l in layers if l['id']==row['layer']]
        require(len(found)==1 and found[0]['kind']=='text' and found[0]['text']==row['text'],'Protected stream wording differs: '+row['layer'])

def build(spec,blobs):
    """Sequential preflight. Retain only immutable hashes and source-bound metadata."""
    from .behavior import Program
    from .composition import compose,png
    from .publication import token
    streams={};used=set();work=0
    for surface,definition in sorted(spec.get('programs',{}).items()):
        if not enabled(definition):continue
        p=Program(definition);base=spec['surfaces'][surface]['artwork']
        w,h=size(spec['artworks'][base]['size']);work+=w*h*p.spec['frames']
        require(work<=1_073_741_824,'Stream publication pixel budget exceeded')
        states={};last_key=None;last_row=None
        for frame in range(p.spec['frames']):
            art=frame_artwork(spec,surface,frame,p);validate_wording(spec,surface,art);key=token(art)
            if key!=last_key:
                im,report=compose(art,spec['resources'],blobs)
                require(im.getchannel('A').getextrema()==(255,255),'Physical stream artwork must be opaque')
                # Stream textures use the same color encoding as ordinary atlas images.
                payload=png(im.convert('RGB'))
                last_row={'composition_sha256':key,'sha256':hashlib.sha256(payload).hexdigest(),'pixel_sha256':report['pixel_sha256'],'layers':[l for l in report['layers'] if l['kind'] in ('text','image')]}
                used.update(report['resources']);last_key=key
            states[frame_name(frame)]={**last_row,'frame':frame}
        streams[surface]={'initial':frame_name(0),'size':[w,h],'states':states}
    return streams,used

def validate(spec,streams,hashes=None):
    from .behavior import Program
    from .publication import token
    import re
    expected={k:v for k,v in spec.get('programs',{}).items() if enabled(v)}
    require(set(streams)==set(expected),'Stream surface evidence mismatch')
    for surface,definition in expected.items():
        p=Program(definition);row=fields(streams[surface],('initial','size','states'),label='stream receipt')
        require(row['size']==spec['artworks'][spec['surfaces'][surface]['artwork']]['size'] and row['initial']==frame_name(0),'Stream dimensions or initial frame changed')
        require(set(row['states'])=={frame_name(f) for f in range(p.spec['frames'])},'Stream frame coverage changed')
        for f in range(p.spec['frames']):
            state=fields(row['states'][frame_name(f)],('composition_sha256','sha256','pixel_sha256','frame','layers'),label='stream frame receipt')
            require(type(state['frame']) is int and state['frame']==f,'Stream clock changed')
            art=frame_artwork(spec,surface,f,p);validate_wording(spec,surface,art)
            require(state['composition_sha256']==token(art) and all(isinstance(state[k],str) and re.fullmatch('[0-9a-f]{64}',state[k]) for k in ('sha256','pixel_sha256')),'Stream composition or hash changed')
            authored=[l for l in art['layers'] if l['kind'] in ('text','image')]
            require(isinstance(state['layers'],list) and len(state['layers'])==len(authored),'Stream content layer coverage changed')
            for a,b in zip(authored,state['layers']):
                require(a['id']==b.get('id') and a['kind']==b.get('kind'),'Stream content identity differs')
                if a['kind']=='text':require(a['text']==b.get('text') and a['font']==b.get('font'),'Stream text receipt differs')
                else:require(a['resource']==b.get('resource'),'Stream image receipt differs')
                if a['kind']=='text' and 'rich' in a:
                    from .rich_text import receipt
                    receipt(a,b,hashes)
                if hashes is not None:
                    resource=a['font'] if a['kind']=='text' else a['resource'];field='font_sha256' if a['kind']=='text' else 'resource_sha256'
                    require(resource in hashes and b.get(field)==hashes[resource],'Stream resource fingerprint changed')

    return streams

def materialize(directory,surface,frame,output):
    """Generate one immutable expected image; never modify the asset registry."""
    from .publication import _unpack,token
    from .composition import compose,png
    d=Path(directory);e=read(d/'fabrication_evidence.json');spec=read(d/'fabrication_recipe.json')
    require(digest(d/'fabrication_recipe.json')==e['recipe_sha256'] and digest(d/'fabrication_inputs.zip')==e['resource_archive_sha256'],'Stream source changed')
    row=e['streams'][surface]['states'][frame_name(frame)]
    art=frame_artwork(spec,surface,frame);validate_wording(spec,surface,art)
    require(token(art)==row['composition_sha256'],'Stream composition differs')
    blobs=_unpack(d/'fabrication_inputs.zip',e['resource_hashes']);im,report=compose(art,spec['resources'],blobs)
    require(im.getchannel('A').getextrema()==(255,255),'Stream opacity changed')
    payload=png(im.convert('RGB'))
    require(hashlib.sha256(payload).hexdigest()==row['sha256'] and report['pixel_sha256']==row['pixel_sha256'] and [l for l in report['layers'] if l['kind'] in ('text','image')]==row['layers'],'Stream raster differs from publication')
    output=Path(output)
    with output.open('wb') as f:f.write(payload)
    return row

class ImageCache:
    """Private per-render disk cache with byte accounting and atomic recovery."""
    def __init__(self,root=None,max_bytes=128*1024*1024):
        self.max_bytes=integer(max_bytes,1024,2**31,'cache byte budget')
        self.temp=tempfile.TemporaryDirectory(prefix='studio-stream-') if root is None else None
        self.root=Path(self.temp.name if self.temp else root);self.root.mkdir(parents=True,exist_ok=True)
        require(not self.root.is_symlink(),'Linked stream cache refused')
    def get(self,row,produce,protected=()):
        import re
        key=row['sha256'];require(isinstance(key,str) and re.fullmatch('[0-9a-f]{64}',key),'Invalid stream cache key')
        path=self.root/(key+'.png')
        require(not path.is_symlink(),'Linked stream cache entry refused')
        if path.is_file() and digest(path)==key:
            os.utime(path,None);self.prune(path,protected);return path
        path.unlink(missing_ok=True)
        fd,tmp=tempfile.mkstemp(prefix='.stream-',suffix='.tmp',dir=self.root);os.close(fd);tmp=Path(tmp)
        try:
            produce(tmp);require(tmp.is_file() and digest(tmp)==key,'Stream cache producer returned wrong bytes')
            require(tmp.stat().st_size<=self.max_bytes,'One stream image exceeds cache budget')
            os.replace(tmp,path)
            try:self.prune(path,protected)
            except ValueError:path.unlink(missing_ok=True);raise
            return path
        finally:tmp.unlink(missing_ok=True)
    def prune(self,keep,protected=()):
        paths=[p for p in self.root.glob('*.png') if p.is_file() and not p.is_symlink()]
        total=sum(p.stat().st_size for p in paths)
        for p in sorted(paths,key=lambda x:(x.stat().st_mtime_ns,x.name)):
            if total<=self.max_bytes:break
            if p!=keep and p not in protected:
                total-=p.stat().st_size;p.unlink()
        require(total<=self.max_bytes,'Stream disk cache budget exceeded')
    def close(self):
        if self.temp:self.temp.cleanup()

def host_image(directory,surface,frame,output):
    import subprocess,sys
    from reference_engine.common import ROOT
    exe=os.environ.get('STUDIO_FABRICATION_PYTHON')
    require(exe and Path(exe).is_file(),'Configure STUDIO_FABRICATION_PYTHON with the Studio host Python')
    r=subprocess.run([exe,'-m','fabrication_engine.stream_worker',str(directory),surface,str(frame),str(output)],cwd=ROOT,capture_output=True,text=True,timeout=120)
    require(r.returncode==0,'Stream raster worker failed: '+r.stderr[-2000:])
