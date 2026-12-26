"""Explicitly authorized reference editing policy, bound to original footage."""
from pathlib import Path
from reference_engine.common import read,write,digest
from studio_core.types import need,fields,text


def get(d):
    d=Path(d);p=d/'editorial_policy.json'
    if not p.is_file():return {'reference':'faithful'}
    doc=read(p);fields(doc,('reference','source_sha256','authorization'),label='editorial policy')
    need(doc['reference']=='visual_recut','unknown reference policy');text(doc['authorization'],'user authorization')
    meta=read(d/'reference.json');need(doc['source_sha256']==meta['sha256']==digest(d/meta['reference']),'editorial policy source changed')
    return doc


def authorize(d,reason):
    from production_engine import workflow
    d=Path(d);text(reason,'user authorization')
    with workflow.lock(d):
        need(workflow.mode(d)=='reference','visual recut policy requires reference mode')
        need(not any((d/f).exists() for f in ('creative_direction.json','preview_manifest.json','approval.json','final_manifest.json')),'authorize visual recut before creative direction or preview')
        ref=read(d/'reference.json');need(digest(d/ref['reference'])==ref['sha256'],'reference changed')
        doc={'reference':'visual_recut','source_sha256':ref['sha256'],'authorization':reason};write(d/'editorial_policy.json',doc);return doc
