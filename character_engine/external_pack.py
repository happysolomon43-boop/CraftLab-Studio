"""Local, user-supplied rig/face archive inspection. No redistribution or code execution."""
import io
import hashlib
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from PIL import Image
from reference_engine.common import digest


def checked_members(z):
    rows={};total=0
    if len(z.infolist())>2000:raise ValueError('Archive member limit exceeded')
    for info in z.infolist():
        name=info.filename;p=PurePosixPath(name)
        if not name or p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name or any(ord(c)<32 for c in name) or stat.S_ISLNK(info.external_attr>>16):raise ValueError('Unsafe archive member: '+name)
        if info.is_dir():continue
        key=name.casefold()
        if key in rows:raise ValueError('Duplicate/case-conflicting archive member')
        total+=info.file_size
        if info.file_size>256*1024**2 or total>1024**3:raise ValueError('Archive unpacked size budget exceeded')
        rows[key]=info
    return rows


def inspect(path):
    path=Path(path);h=digest(path);assets=[];docs=[];ignored=[]
    with zipfile.ZipFile(path) as z:
        for info in checked_members(z).values():
            p=PurePosixPath(info.filename);suffix=p.suffix.lower()
            if suffix not in ('.png','.blend'):
                if suffix=='.txt' and info.file_size<=65536:docs.append({'member':info.filename,'text':z.read(info).decode('utf8',errors='replace')})
                else:ignored.append(info.filename)
                continue
            raw=z.read(info);row={'member':info.filename,'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'kind':'face_png' if suffix=='.png' else 'blend_rig_candidate'}
            if suffix=='.png':
                with Image.open(io.BytesIO(raw)) as im:
                    if im.format!='PNG' or max(im.size)>4096 or min(im.size)<1:raise ValueError('Unsupported face image: '+info.filename)
                    row.update(size=list(im.size),mode=im.mode,alpha='A' in im.getbands() or 'transparency' in im.info);im.verify()
            else:
                if not raw.startswith((b'BLENDER',b'\x28\xb5\x2f\xfd',b'\x1f\x8b')):raise ValueError('Unsupported Blender container signature: '+info.filename)
                row['inspection']='Requires Blender inspection of armature, drivers, constraints, materials and rest axes'
            assets.append(row)
    if digest(path)!=h:raise ValueError('Source archive changed during inspection')
    return {'schema':'external-character-pack/v1','source_sha256':h,'assets':assets,'documentation':docs,'ignored_members':ignored,'redistribution_authorized':False,'requires_review':True}


def extract(path,report,member,output):
    """Copy one explicitly selected asset to an unused local file, no scripts."""
    path=Path(path);output=Path(output)
    if report.get('schema')!='external-character-pack/v1' or report.get('source_sha256')!=digest(path):raise ValueError('Stale pack report')
    rows=[x for x in report['assets'] if x['member']==member]
    if len(rows)!=1:raise ValueError('Select one inspected member')
    suffix=PurePosixPath(member).suffix.lower()
    if suffix not in ('.png','.blend') or output.suffix.lower()!=suffix or output.exists():raise ValueError('Choose unused matching PNG or BLEND output')
    with zipfile.ZipFile(path) as z:
        info=checked_members(z).get(member.casefold())
        if info is None or info.filename!=member:raise ValueError('Inspected member missing')
        data=z.read(info)
    if hashlib.sha256(data).hexdigest()!=rows[0]['sha256'] or digest(path)!=report['source_sha256']:raise ValueError('Asset changed')
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('xb') as f:f.write(data)
    return {'path':str(output),'sha256':digest(output),'source_sha256':report['source_sha256'],'member':member,'redistribution_authorized':False}
