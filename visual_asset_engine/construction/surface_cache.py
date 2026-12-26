"""Binary evaluated-surface sequence: `surfaces.npz` + `surface_index.json`.

Frames are written and read one at a time, and arrays are content addressed, so
static geometry and constant topology are stored once however long the shot is.
Decoding returns exactly the lists that were hashed into the receipt. Assets
published earlier as `surfaces.json` stay readable.
"""
import collections.abc, hashlib, io, json, re, zipfile
from pathlib import Path

import numpy as np

from production_engine import kernel as K
from reference_engine.common import identifier, write

SCHEMA='studio-native-surfaces/v1'
INDEX_SCHEMA='studio-native-surface-cache/v1'
INDEX='surface_index.json'
ARRAYS='surfaces.npz'
LEGACY='surfaces.json'
FILES=frozenset({INDEX,ARRAYS})
MAX_ARRAY_BYTES=256*1024**2
_KEY=re.compile(r'[0-9a-f]{40}\Z')
_KINDS={'v':'<f8','t':'<i4'}


def _key(array):
    h=hashlib.sha256(('%s%s'%(array.dtype.str,array.shape)).encode());h.update(array.tobytes())
    return h.hexdigest()[:40]


class Writer:
    """Append frames in order; `close()` writes the index last."""
    def __init__(self,directory):
        self.directory=Path(directory)
        K.need(not (self.directory/ARRAYS).exists() and not (self.directory/INDEX).exists(),'Surface cache already exists')
        self.zip=zipfile.ZipFile(self.directory/ARRAYS,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=4)
        self.stored=set();self.frames=[]

    def _put(self,rows,kind):
        array=np.asarray(rows,dtype=_KINDS[kind])
        K.need(array.ndim==2 and array.shape[1]==3 and array.nbytes<=MAX_ARRAY_BYTES,'Invalid surface array')
        key=_key(array)
        if key not in self.stored:
            buffer=io.BytesIO();np.lib.format.write_array(buffer,array,allow_pickle=False)
            # Fixed timestamp: identical surfaces give identical archive bytes.
            info=zipfile.ZipInfo(key+'.npy',date_time=(1980,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED
            self.zip.writestr(info,buffer.getvalue());self.stored.add(key)
        return key

    def add(self,surface):
        components={}
        for name,mesh in surface['components'].items():
            K.need(bool(mesh['triangles']),'Empty evaluated surface: '+name)
            components[name]={'v':self._put(mesh['vertices'],'v'),'t':self._put(mesh['triangles'],'t')}
        self.frames.append({'frame':surface['frame'],'components':components})

    def close(self):
        self.zip.close()
        write(self.directory/INDEX,{'schema':INDEX_SCHEMA,'arrays':ARRAYS,'frames':self.frames})

    def __enter__(self):return self

    def __exit__(self,kind,value,trace):
        if kind is None:self.close()
        else:self.zip.close()


class Frames(collections.abc.Sequence):
    """Lazy, bounded view of the cached frames."""
    def __init__(self,directory,rows):
        self.path=Path(directory)/ARRAYS;self.rows=rows;self._zip=None;self._cache={}
        with zipfile.ZipFile(self.path) as z:
            infos=z.infolist()
            K.need(len({i.filename for i in infos})==len(infos),'Duplicate surface array')
            K.need(all(i.filename.endswith('.npy') and _KEY.match(i.filename[:-4]) and i.file_size<=MAX_ARRAY_BYTES+4096 for i in infos),
                   'Invalid surface archive member')
            self.members={i.filename[:-4] for i in infos}
        used={c[k] for row in rows for c in row['components'].values() for k in ('v','t')}
        K.need(used==self.members,'Surface index and arrays differ')

    @property
    def frame_numbers(self):return [r['frame'] for r in self.rows]

    def __len__(self):return len(self.rows)

    def _array(self,key,kind):
        if key not in self._cache:
            if self._zip is None:self._zip=zipfile.ZipFile(self.path)
            array=np.load(io.BytesIO(self._zip.read(key+'.npy')),allow_pickle=False)
            K.need(array.dtype.str==_KINDS[kind] and array.ndim==2 and array.shape[1]==3 and _key(array)==key,
                   'Surface array changed: '+key)
            if len(self._cache)>=64:self._cache.pop(next(iter(self._cache)))
            self._cache[key]=array
        return self._cache[key].tolist()

    def __getitem__(self,index):
        if isinstance(index,slice):return [self[i] for i in range(*index.indices(len(self)))]
        row=self.rows[index]
        return {'frame':row['frame'],'components':{n:{'vertices':self._array(c['v'],'v'),'triangles':self._array(c['t'],'t')}
                                                  for n,c in row['components'].items()}}


def files_present(directory):
    """The surface member names a publication directory uses."""
    directory=Path(directory)
    if (directory/INDEX).is_file():
        K.need(not (directory/LEGACY).exists(),'Ambiguous surface evidence');return set(FILES)
    return {LEGACY}


def load(directory):
    """Return {'schema', 'frames'} for either storage format."""
    directory=Path(directory)
    if not (directory/INDEX).is_file():return K.read(K.safe_file(directory,LEGACY))
    index=K.read(K.safe_file(directory,INDEX));K.safe_file(directory,ARRAYS)
    K.fields(index,('schema','arrays','frames'))
    K.need(index['schema']==INDEX_SCHEMA and index['arrays']==ARRAYS and isinstance(index['frames'],list),'Invalid surface index')
    for row in index['frames']:
        K.fields(row,('frame','components'));K.integer(row['frame'],0,100000,'native sample frame')
        K.need(isinstance(row['components'],dict) and len(row['components'])<=1024,'Invalid surface index components')
        for name,entry in row['components'].items():
            identifier(name);K.fields(entry,('v','t'))
            K.need(all(isinstance(entry[k],str) and _KEY.match(entry[k]) for k in ('v','t')),'Invalid surface array key')
    return {'schema':SCHEMA,'frames':Frames(directory,index['frames'])}
