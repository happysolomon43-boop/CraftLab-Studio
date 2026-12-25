"""Measured, source-bound 2D landmark comparisons, not automatic anatomy recognition.

An author identifies corresponding *visible* landmarks on comparable views. The
controller verifies both exact images and computes dimensionless projected ratios
in pixel coordinates (not normalized-coordinate distances). No hidden geometry,
pose equivalence, or artistic quality is inferred from a ratio.
"""
from pathlib import Path
import math
from . import kernel as K
from reference_engine.common import digest, project


def _points(rows):
    K.need(isinstance(rows,dict) and 3<=len(rows)<=64,'Supply 3–64 corresponding visible landmarks')
    for k,p in rows.items():
        K.text(k,'landmark name');K.need(isinstance(p,list) and len(p)==2 and all(type(x) in (int,float) and math.isfinite(x) and 0<=x<=1 for x in p),'Landmark coordinates must be finite normalized image coordinates')
    return rows


def validate_specs(d,src):
    specs=d.get('reference_landmarks',{})
    K.need(isinstance(specs,dict) and set(specs)<={x['id'] for x in d['subjects']},'Unknown landmark subject')
    for sid,rows in specs.items():
        K.need(src['mode'] in ('reference','hybrid') and isinstance(rows,list) and 1<=len(rows)<=12,'Landmark studies require protected visual source evidence')
        ids=set()
        for r in rows:
            K.fields(r,('id','image','view','points','ratios'));K.text(r['id'],'landmark study');K.need(r['id'] not in ids,'Duplicate landmark study');ids.add(r['id'])
            K.need(r['image'] in src['reference_evidence'] and Path(r['image']).suffix.lower() in ('.jpg','.jpeg','.png','.webp'),'Landmark source must be a protected reference image')
            K.text(r['view'],'required comparable viewpoint and pose');pts=_points(r['points']);K.need(isinstance(r['ratios'],list) and 1<=len(r['ratios'])<=32,'Supply bounded landmark ratios');names=set()
            for m in r['ratios']:
                K.fields(m,('id','numerator','denominator','relative_tolerance'));K.text(m['id'],'ratio name');K.need(m['id'] not in names,'Duplicate ratio name');names.add(m['id'])
                for key in ('numerator','denominator'):
                    v=m[key];K.need(isinstance(v,list) and len(v)==2 and v[0]!=v[1] and all(x in pts for x in v),'Ratio must reference two distinct known landmarks')
                K.need(type(m['relative_tolerance']) in (float,int) and math.isfinite(m['relative_tolerance']) and 0<m['relative_tolerance']<=1,'Specify a positive relative tolerance up to one')
    return specs


def _image(path,expected):
    from PIL import Image
    K.need(digest(path)==expected,'Landmark evidence image changed')
    with Image.open(path) as im:
        K.need(im.format in ('PNG','JPEG','WEBP') and 0<im.width*im.height<=32_000_000,'Bounded decoded landmark image required');im.load();return im.size


def ratios(spec,reference_size,candidate_points,candidate_size):
    source=_points(spec['points']);cand=_points(candidate_points);K.need(set(source)==set(cand),'Identify every corresponding landmark')
    def value(points,size,pair):
        a,b=(points[k] for k in pair);v=math.hypot((a[0]-b[0])*size[0],(a[1]-b[1])*size[1]);K.need(v>=2,'Degenerate or subpixel landmark baseline');return v
    result={}
    for m in spec['ratios']:
        a=value(source,reference_size,m['numerator'])/value(source,reference_size,m['denominator']);b=value(cand,candidate_size,m['numerator'])/value(cand,candidate_size,m['denominator']);err=abs(b-a)/a
        result[m['id']]={'reference_ratio':a,'candidate_ratio':b,'relative_error':err,'relative_tolerance':m['relative_tolerance'],'pass':err<=m['relative_tolerance']}
    return result


def compare(root,s,sid,winner,rows):
    from .art_direction import observation
    p=s['contract']['progressive'];src=p['source'];specs=validate_specs(p['design'],src).get(sid,[])
    K.need(isinstance(rows,dict) and set(rows)=={x['id'] for x in specs},'Complete every protected reference landmark study')
    if not specs:return {}
    source_root=Path(root) if src['mode']!='hybrid' else project(K.read(K.safe_file(root,'production.json'))['visual_project'])
    out={}
    for r in specs:
        a=rows[r['id']];K.fields(a,('candidate_image','points','view_observation'));observation(a['view_observation'],'matched viewpoint and pose observation');path=a['candidate_image'];K.need(path in winner['files'],'Landmark comparison must use an actual winning-candidate native inspection image')
        ref_hash=src['reference_evidence'][r['image']];cand_hash=winner['files'][path]
        result=ratios(r,_image(K.safe_file(source_root,r['image']),ref_hash),a['points'],_image(K.safe_file(root,path),cand_hash))
        K.need(all(x['pass'] for x in result.values()),'Protected landmark tolerance not achieved: '+sid+'/'+r['id'])
        out[r['id']]={'source_sha256':ref_hash,'candidate_sha256':cand_hash,'study_sha256':K.canonical(r),'annotation_sha256':K.canonical(a),'ratios':result,'scope':'authored visible landmark correspondences; automatic projected ratios, not inferred 3D likeness or artistic judgment'}
    return out


def template(d,sid):
    return {r['id']:{'candidate_image':'','points':{k:[] for k in r['points']},'view_observation':''} for r in d.get('reference_landmarks',{}).get(sid,[])}
