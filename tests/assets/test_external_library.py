import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from visual_asset_engine import external_library as ext
from production_engine.tool_selection import match
from physics_engine import assets

OBJ = b'v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n'


def item(fid, name, parent, data=OBJ):
    return {'id':fid,'name':name,'parents':[parent],'mimeType':'application/octet-stream','size':str(len(data)),'version':'1','md5Checksum':hashlib.md5(data).hexdigest(),'sha256Checksum':hashlib.sha256(data).hexdigest(),'capabilities':{'canDownload':True}}


class FakeDrive:
    def __init__(self):
        self.records={'root':{'id':'root','name':'Root','mimeType':ext.FOLDER},'furniture':{'id':'furniture','name':'Furniture','mimeType':ext.FOLDER,'parents':['root']},'chair':item('chair','Chair.obj','furniture'),'pack':{**item('pack','Huge.zip','root'),'size':str(100_000_000_000)}}
        self.media_calls=[];self.payload=OBJ
    def metadata(self,fid,keys):return copy.deepcopy(self.records[fid])
    def children(self,fid,keys):return [copy.deepcopy(r) for r in self.records.values() if fid in r.get('parents',[])]
    def media(self,fid,keys):self.media_calls.append(fid);return io.BytesIO(self.payload)


class ExternalLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.d=Path(self.tmp.name)
        self.env=patch.dict(os.environ,{'STUDIO_EXTERNAL_ASSETS_DIR':str(self.d/'external')});self.env.start();self.addCleanup(self.env.stop)
        self.lib=patch.object(assets,'LIB',self.d/'props');self.lib.start();self.addCleanup(self.lib.stop)
        self.drive=FakeDrive();ext.register('demo','https://drive.google.com/drive/u/0/mobile/folders/root?usp=sharing')
    def index(self):return ext.index('demo',allow_external=True,client=self.drive)
    def fetch(self,**kw):return ext.fetch('demo','chair',max_bytes=1000,allow_external=True,client=self.drive,**kw)
    def test_metadata_only_and_search(self):
        r=self.index();self.assertEqual(r['indexed_files'],2);self.assertEqual(r['asset_bytes_downloaded'],0);self.assertEqual(self.drive.media_calls,[])
        self.assertEqual(ext.search('demo','furniture chair',asset_kind='model')['results'][0]['id'],'chair');self.assertFalse(ext.summaries()[0]['production_ready'])
        self.assertEqual(match('external_asset',['indexed_external_source','asset_description'])['selected'],'visual external-search')
    def test_permission_budget_and_membership(self):
        with self.assertRaises(ValueError):ext.index('demo',client=self.drive)
        self.index()
        for fid,budget,allowed in [('chair',1000,False),('pack',1000,True),('unknown',1000,True)]:
            with self.assertRaises(ValueError):ext.fetch('demo',fid,max_bytes=budget,allow_external=allowed,client=self.drive)
        self.assertEqual(self.drive.media_calls,[])
    def test_fetch_cache_and_publish(self):
        self.index();r=self.fetch();self.assertEqual(r['network_asset_bytes'],len(OBJ));self.assertEqual(Path(r['path']).read_bytes(),OBJ)
        hit=ext.fetch('demo','chair',max_bytes=1000);self.assertTrue(hit['cache_hit']);self.assertEqual(hit['network_asset_bytes'],0);self.assertEqual(self.drive.media_calls,['chair'])
        m=ext.publish_prop('demo','chair','chair_v1',license='Original test fixture',author='Test author');self.assertEqual(m['asset'],'chair_v1');self.assertEqual(json.loads(m['source'])['sha256'],r['sha256'])
        _,manifest=assets.get('chair_v1');self.assertEqual(manifest,m)
        self.drive.records['chair']['version']='2';self.index();self.assertEqual(assets.get('chair_v1')[1],m);self.assertTrue(Path(r['path']).exists())
    def test_failed_download_not_published(self):
        self.index();self.drive.payload=OBJ[:-1]
        with self.assertRaisesRegex(ValueError,'checksum mismatch'):self.fetch()
        self.assertFalse(ext.cache_dir('demo',ext.selected('demo','chair')).exists())
        self.drive.payload=OBJ+b'excess'
        with self.assertRaisesRegex(ValueError,'exceeded'):self.fetch()
        self.assertFalse(ext.cache_dir('demo',ext.selected('demo','chair')).exists())
    def test_stale_index_and_tampered_cache(self):
        self.index();self.drive.records['chair']['version']='2'
        with self.assertRaisesRegex(ValueError,'refresh'):self.fetch()
        self.assertEqual(self.drive.media_calls,[]);self.index();r=self.fetch();Path(r['path']).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'integrity'):ext.fetch('demo','chair',max_bytes=1000)
    def test_invalid_link_and_index_failure_preserves_previous(self):
        with self.assertRaises(ValueError):ext.register('bad','https://drive.google.com.evil.test/drive/folders/root')
        self.index();old=ext.catalog('demo');self.drive.records['chair']['parents']=['root'];self.drive.records['pack']['parents']=['wrong']
        with self.assertRaises(ValueError):ext.index('demo',allow_external=True,max_entries=1,client=self.drive)
        self.assertEqual(ext.catalog('demo'),old)
    def test_api_pagination_and_incomplete_search(self):
        drive=object.__new__(ext.Drive)
        with patch.object(drive,'json',side_effect=[{'files':[{'id':'one'}],'nextPageToken':'next'},{'files':[{'id':'two'}]}]) as mocked:
            self.assertEqual(list(drive.children('root',[])),[{'id':'one'},{'id':'two'}]);self.assertEqual(mocked.call_args.kwargs['params']['pageToken'],'next')
        with patch.object(drive,'json',return_value={'incompleteSearch':True}):
            with self.assertRaises(ValueError):list(drive.children('root',[]))
