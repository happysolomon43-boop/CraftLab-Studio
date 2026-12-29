"""Authorized remote asset intake. Remote entries are candidates, not installed geometry."""
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

from reference_engine.common import digest, identifier, read, write
from production_engine.workspace import reservation

API = 'https://www.googleapis.com/drive/v3/files'
FOLDER = 'application/vnd.google-apps.folder'
FIELDS = 'id,name,mimeType,size,version,md5Checksum,sha256Checksum,resourceKey,parents,trashed,capabilities(canDownload)'
MODELS = {'.obj', '.fbx', '.blend', '.glb', '.gltf', '.dae', '.stl', '.ply', '.usd', '.usdz', '.usdc', '.rbxm', '.rbxmx'}
ARCHIVES = {'.zip', '.rar', '.7z', '.tar', '.gz'}
TEXTURES = {'.png', '.jpg', '.jpeg', '.webp', '.tga', '.exr', '.hdr', '.dds', '.bmp', '.mtl', '.bin'}


def root():
    env = os.environ.get('STUDIO_EXTERNAL_ASSETS_DIR')
    if env:
        return Path(env).expanduser().resolve()
    new_dir = Path.home()/'.cache'/'craftlab_studio'/'external_assets'
    legacy_dir = Path.home()/'.cache'/'roblox_reference_studio'/'external_assets'
    if not new_dir.exists() and legacy_dir.exists():
        return legacy_dir.resolve()
    return new_dir.resolve()


def drive_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', value):
        raise ValueError('Invalid Drive identifier')
    return value


def folder_link(url):
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc != 'drive.google.com':
        raise ValueError('Expected a Google Drive HTTPS folder link')
    m = re.search(r'/folders/([A-Za-z0-9_-]+)(?:/|$)', u.path)
    if not m:
        raise ValueError('Expected a Google Drive folder link')
    key = parse_qs(u.query).get('resourcekey', [None])[0]
    return drive_id(m.group(1)), drive_id(key) if key else None


def source_path(name):
    return root()/'sources'/identifier(name)/'source.json'


def register(name, url):
    folder, key = folder_link(url)
    p = source_path(name)
    value = {'schema': 1, 'name': name, 'provider': 'google_drive', 'folder_id': folder, 'resource_key': key}
    with reservation(p.parent.parent/('.'+name+'.lock')):
        if p.exists() and read(p) != value:
            raise ValueError('Source already registered; choose a new source name')
        if not p.exists():
            write(p, value)
    return {**value, 'status': 'registered_not_indexed'}


def source(name):
    p = source_path(name)
    if not p.is_file():
        raise ValueError('Register an external source first')
    return read(p)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Drive:
    """Read-only API requests. Credentials live only in the process environment."""
    def __init__(self):
        self.key = os.environ.get('STUDIO_DRIVE_API_KEY')
        self.token = os.environ.get('STUDIO_DRIVE_ACCESS_TOKEN')
        if not (self.token or self.key):
            raise ValueError('Set STUDIO_DRIVE_API_KEY for public folders or STUDIO_DRIVE_ACCESS_TOKEN with Drive read-only access')
        self.opener = build_opener(NoRedirect())

    def request(self, path='', params=None, resource_keys=()):
        params = dict(params or {})
        headers = {'Accept-Encoding': 'identity'}
        if self.token:
            headers['Authorization'] = 'Bearer '+self.token
        else:
            params['key'] = self.key
        if resource_keys:
            headers['X-Goog-Drive-Resource-Keys'] = ','.join(drive_id(a)+'/'+drive_id(b) for a,b in resource_keys if b)
        try:
            return self.opener.open(Request(API+path+'?'+urlencode(params), headers=headers), timeout=60)
        except HTTPError as e:
            raise ValueError(f'Drive API returned HTTP {e.code}; check permission, credentials and quota') from None
        except (URLError, TimeoutError) as e:
            raise ValueError('Drive API request failed; check network connectivity') from None

    def json(self, path='', params=None, resource_keys=()):
        with self.request(path, params, resource_keys) as response:
            data = response.read(16*1024*1024+1)
        if len(data)>16*1024*1024:
            raise ValueError('Drive metadata page exceeds limit')
        return json.loads(data)

    def metadata(self, file_id, keys):
        return self.json('/'+drive_id(file_id), {'fields': FIELDS, 'supportsAllDrives': 'true'}, keys)

    def children(self, folder, keys):
        token = None
        seen = set()
        while True:
            args = {'q': "'"+drive_id(folder)+"' in parents and trashed = false", 'fields': 'nextPageToken,incompleteSearch,files('+FIELDS+')', 'pageSize': 1000, 'supportsAllDrives': 'true', 'includeItemsFromAllDrives': 'true'}
            if token:
                args['pageToken'] = token
            page = self.json(params=args, resource_keys=keys)
            if page.get('incompleteSearch'):
                raise ValueError('Drive reported an incomplete search; existing index unchanged')
            yield from page.get('files', [])
            token = page.get('nextPageToken')
            if not token:
                break
            if token in seen:
                raise ValueError('Repeated Drive page token')
            seen.add(token)

    def media(self, file_id, keys):
        return self.request('/'+drive_id(file_id), {'alt':'media','supportsAllDrives':'true'}, keys)


def kind(name):
    ext = Path(name).suffix.lower()
    return 'model' if ext in MODELS else 'archive' if ext in ARCHIVES else 'dependency' if ext in TEXTURES else 'other'


def row(raw, parents):
    name = raw['name']
    if not isinstance(name,str) or not name or len(name)>1024:
        raise ValueError('Invalid remote filename')
    version = str(raw.get('version',''))
    if not version.isdecimal():
        raise ValueError('Missing Drive version')
    size = int(raw['size']) if 'size' in raw else None
    if size is not None and size<0:
        raise ValueError('Invalid file size')
    return {'id':drive_id(raw['id']), 'name':name, 'folders':parents, 'mime_type':raw['mimeType'], 'size':size, 'version':version, 'md5':raw.get('md5Checksum'), 'sha256':raw.get('sha256Checksum'), 'resource_key':raw.get('resourceKey'), 'can_download':raw.get('capabilities',{}).get('canDownload') is True, 'kind':kind(name)}


def index(name, *, allow_external=False, max_entries=100000, client=None):
    if not allow_external:
        raise ValueError('Indexing requires --allow-external')
    if type(max_entries) is not int or not 1<=max_entries<=1000000:
        raise ValueError('Invalid metadata entry limit')
    src=source(name); client=client or Drive(); keys=[(src['folder_id'],src['resource_key'])] if src['resource_key'] else []
    folder=client.metadata(src['folder_id'],keys)
    if folder.get('mimeType')!=FOLDER or folder.get('trashed'):
        raise ValueError('Registered source is not an accessible folder')
    pending=[(src['folder_id'],[],keys)]; seen=set(); entries={}; count=0; skipped=0
    while pending:
        fid, parents, chain=pending.pop()
        if fid in seen:
            continue
        seen.add(fid)
        for item in client.children(fid,chain):
            count+=1
            if count>max_entries:
                raise ValueError('Metadata entry limit exceeded; existing index unchanged')
            iid=drive_id(item['id'])
            if item.get('trashed') or fid not in item.get('parents',[]):
                raise ValueError('Unexpected file outside requested folder')
            if item['mimeType']==FOLDER:
                pending.append((iid,parents+[item['name']],chain+([(iid,item['resourceKey'])] if item.get('resourceKey') else [])))
            elif item['mimeType'].startswith('application/vnd.google-apps.'):
                skipped+=1 # No traversal of shortcuts or native Workspace exports.
            else:
                candidate=row(item,parents);candidate['resource_keys']=chain+([(iid,item['resourceKey'])] if item.get('resourceKey') else [])
                if iid in entries and entries[iid]!=candidate:
                    raise ValueError('File changed during indexing or has multiple paths')
                entries[iid]=candidate
    doc={'schema':1,'source':name,'folder_id':src['folder_id'],'entries':sorted(entries.values(),key=lambda r:r['id']),'skipped_google_items':skipped}
    with reservation(source_path(name).parent/'.index_lock'):
        write(source_path(name).parent/'index.json',doc)
    return {'source':name,'indexed_files':len(entries),'known_bytes':sum(r['size'] or 0 for r in entries.values()),'unknown_sizes':sum(r['size'] is None for r in entries.values()),'skipped_google_items':skipped,'asset_bytes_downloaded':0}


def catalog(name):
    src=source(name); path=source_path(name).parent/'index.json'
    if not path.is_file():
        raise ValueError('External source has not been indexed')
    doc=read(path)
    if doc['source']!=name or doc['folder_id']!=src['folder_id']:
        raise ValueError('External index source mismatch')
    return doc['entries']


def summaries():
    result=[]
    for p in sorted((root()/'sources').glob('*/source.json')):
        src=read(p); ip=p.parent/'index.json'; result.append({'source':src['name'],'provider':'google_drive','status':'indexed' if ip.is_file() else 'registered','search_command':'visual external-search '+src['name']+' QUERY','production_ready':False})
    return result


def search(name, query='', *, asset_kind=None, limit=30):
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError('Search limit must be 1..1000')
    terms=query.casefold().split(); results=[]
    for r in catalog(name):
        text='/'.join(r['folders']+[r['name']]).casefold()
        if (asset_kind and r['kind']!=asset_kind) or not all(t in text for t in terms):
            continue
        results.append({k:v for k,v in r.items() if k not in ('resource_keys','resource_key')})
    results.sort(key=lambda x:(x['kind'] not in ('model','archive'),x['name'].casefold(),x['id']))
    return {'source':name,'matches':len(results),'results':results[:limit],'production_ready':False}


def selected(name, file_id):
    file_id=drive_id(file_id)
    for r in catalog(name):
        if r['id']==file_id:
            return r
    raise ValueError('File is not in this registered source index')


def cache_dir(name,r):
    return root()/'cache'/identifier(name)/drive_id(r['id'])/drive_id(r['version'])


def local_filename(name):
    # Never let remote filenames choose filesystem paths or create executable extensions.
    ext=Path(name).suffix.lower()
    if ext not in MODELS|ARCHIVES|TEXTURES:
        ext='.bin'
    return 'asset'+ext


def cached(name,r):
    d=cache_dir(name,r); receipt=read(d/'receipt.json'); p=d/local_filename(r['name'])
    if p.is_symlink() or not p.is_file() or receipt['source']!=name or receipt['id']!=r['id'] or receipt['version']!=r['version'] or receipt['bytes']!=p.stat().st_size or receipt['bytes']!=r['size'] or receipt['sha256']!=digest(p) or (r['sha256'] and receipt['sha256']!=r['sha256'].lower()):
        raise ValueError('Cached asset failed integrity validation')
    return p,receipt


def fetch(name,file_id,*,max_bytes,allow_external=False,client=None):
    if type(max_bytes) is not int or max_bytes<=0:
        raise ValueError('Supply a positive explicit byte budget')
    r=selected(name,file_id); d=cache_dir(name,r)
    if d.exists():
        p,receipt=cached(name,r)
        return {**receipt,'path':str(p),'network_asset_bytes':0,'cache_hit':True}
    if not allow_external:
        raise ValueError('Downloading requires --allow-external')
    if r['kind']=='other' or not r['can_download'] or r['size'] is None or r['size']<=0 or r['size']>max_bytes:
        raise ValueError('File not downloadable, supported, or within the explicit byte budget')
    client=client or Drive(); keys=r['resource_keys']; d.parent.mkdir(parents=True,exist_ok=True)
    def check():
        raw=client.metadata(file_id,keys)
        if raw.get('trashed'):
            raise ValueError('Drive file was trashed; refresh the index')
        current=row(raw,r['folders'])
        if any(current[k]!=r[k] for k in ('id','name','size','version','md5','sha256','mime_type')) or not current['can_download']:
            raise ValueError('Drive file revision or permission changed; refresh the index')
    with reservation(d.parent/('.'+r['version']+'.lock')):
        if d.exists():
            p,receipt=cached(name,r)
            return {**receipt,'path':str(p),'network_asset_bytes':0,'cache_hit':True}
        check()
        if shutil.disk_usage(d.parent).free<r['size']:
            raise ValueError('Insufficient local cache storage')
        stage=Path(tempfile.mkdtemp(prefix='.download-',dir=d.parent))
        try:
            p=stage/local_filename(r['name']); sha=hashlib.sha256(); md5=hashlib.md5(usedforsecurity=False); count=0
            with client.media(file_id,keys) as response,p.open('wb') as out:
                for chunk in iter(lambda:response.read(1024*1024),b''):
                    count+=len(chunk)
                    if count>min(max_bytes,r['size']):
                        raise ValueError('Download exceeded selected asset size or budget')
                    sha.update(chunk);md5.update(chunk);out.write(chunk)
                out.flush();os.fsync(out.fileno())
            if count!=r['size'] or (r['md5'] and r['md5'].lower()!=md5.hexdigest()) or (r['sha256'] and r['sha256'].lower()!=sha.hexdigest()):
                raise ValueError('Download size or checksum mismatch')
            check()
            receipt={'schema':1,'source':name,'id':file_id,'version':r['version'],'original_name':r['name'],'bytes':count,'sha256':sha.hexdigest(),'upstream_checksum_verified':bool(r['sha256'] or r['md5']),'status':'downloaded_unreviewed'}
            write(stage/'receipt.json',receipt);stage.rename(d)
            return {**receipt,'path':str(d/p.name),'network_asset_bytes':count,'cache_hit':False}
        finally:
            if stage.exists():shutil.rmtree(stage)


DONOR_FORMATS=('.glb','.blend')


def donor_root():
    return Path(os.environ.get('STUDIO_DONOR_DIR',root()/'donors')).expanduser().resolve()


def intake_donor(path,asset,*,license,author,source,expected_sha256):
    """Freeze one reviewed .glb/.blend donor with its rights and provenance."""
    if not all(isinstance(v,str) and v.strip() for v in (license,author,source)):
        raise ValueError('Record actual rights, author and source before intake')
    identifier(asset);p=Path(path)
    if p.is_symlink() or not p.is_file() or p.suffix.lower() not in DONOR_FORMATS:
        raise ValueError('Donor intake takes a local .glb or .blend file')
    if digest(p)!=expected_sha256:
        raise ValueError('Donor differs from the reviewed SHA-256')
    from visual_asset_engine.models import inspect_file
    info=inspect_file(p)
    destination=donor_root()/asset;destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():
        raise ValueError('Donor assets are immutable; choose a new asset id')
    stage=Path(tempfile.mkdtemp(prefix='.donor-',dir=destination.parent))
    try:
        name='donor'+p.suffix.lower();shutil.copyfile(p,stage/name)
        if digest(stage/name)!=expected_sha256:
            raise ValueError('Donor changed while being copied')
        write(stage/'provenance.json',{'schema':'studio-donor/v1','asset':asset,'file':name,'sha256':expected_sha256,
              'license':license,'author':author,'source':source,'inspection':info,'status':'intake_unreviewed_geometry'})
        stage.rename(destination)
    finally:
        if stage.exists():shutil.rmtree(stage)
    return destination


def verify_donor(asset):
    folder=donor_root()/identifier(asset);record=read(folder/'provenance.json')
    target=folder/record['file']
    if record.get('schema')!='studio-donor/v1' or target.parent!=folder or target.is_symlink() or digest(target)!=record['sha256']:
        raise ValueError('Donor asset changed since intake')
    return target,record


def publish_prop(name,file_id,asset,*,license,author,scale=1.,texture_id=None):
    """Publish a reviewed, cached OBJ through the existing managed prop registry."""
    if not all(isinstance(v,str) and v.strip() for v in (license,author)):
        raise ValueError('Record actual rights and author before publication')
    r=selected(name,file_id);p,receipt=cached(name,r)
    if p.suffix!='.obj':
        raise ValueError('Direct publication requires a triangulated OBJ; use existing model inspection/extraction for other formats')
    from visual_asset_engine.models import inspect_file
    info=inspect_file(p)
    if info['counts']['nontriangular_faces'] or len(info['materials'])>1:
        raise ValueError('Use a triangulated single-material OBJ or existing conversion tools')
    texture=None;provenance={'provider':'google_drive','source':name,'id':file_id,'version':r['version'],'sha256':receipt['sha256']}
    if texture_id:
        t=selected(name,texture_id);texture,tr=cached(name,t)
        if texture.suffix not in ('.png','.jpg','.jpeg','.webp'):
            raise ValueError('Use a compatible reviewed texture')
        provenance['texture']={'id':texture_id,'version':t['version'],'sha256':tr['sha256']}
    from physics_engine.assets import register as register_prop
    return register_prop(p,asset,license,json.dumps(provenance,sort_keys=True),author,scale=scale,texture=texture)
