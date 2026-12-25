"""Source-bound T13 information-carrier studies and actual picture review."""
from pathlib import Path
import math
from . import kernel as K,reference_landmarks as L,art_direction as A
from reference_engine.common import digest,project

CRITERIA=('graphical_hierarchy','typographic_craft','physical_form','surface_optics','information_readability','functional_continuity','visual_identity')

def crop_rect(r):
    K.need(isinstance(r,list) and len(r)==4 and all(type(x) in (int,float) and math.isfinite(x) and 0<=x<=1 for x in r),'Expected normalized crop rectangle')
    x,y,w,h=r;K.need(w>0 and h>0 and x+w<=1+1e-9 and y+h<=1+1e-9,'Crop outside image');return r

def validate(d,src):
    studies=d.get('surface_studies',{});K.need(isinstance(studies,dict) and len(studies)<=128,'Invalid T13 study map')
    if not studies:return studies
    instances={i['id']:i for i in d['instances']};req={r['id']:r for r in d['requirements']}
    for key,row in studies.items():
        K.text(key,'T13 study id');K.fields(row,('instance','requirement','surface','frames','purpose','basis','uncertainty','source','criteria'))
        K.need(row['instance'] in instances and row['requirement'] in req,'T13 study lacks exact requirement or instance')
        inst=instances[row['instance']];r=req[row['requirement']]
        K.need(r['kind']=='content' and r.get('subject')==inst['subject'],'T13 study must fulfill a typed content requirement')
        K.need(any(a.get('surface')==row['surface'] for a in inst.get('content',[])),'T13 study lacks exact named-surface content assertion')
        K.text(row['purpose'],'information purpose');K.text(row['uncertainty'],'uncertainty and authorized reconstruction limits')
        K.need(row['basis'] in ('observed','stated','estimated','authored'),'Unknown T13 evidence basis')
        fs=row['frames'];a=max(inst['interval'][0],r['interval'][0]);z=min(inst['interval'][1],r['interval'][1])
        K.need(isinstance(fs,list) and 1<=len(fs)<=120 and all(type(f) is int and a<=f<z for f in fs) and fs==sorted(set(fs)) and fs[0]==a and fs[-1]==z-1,'T13 frames must cover the information window boundaries')
        criteria=row['criteria'];K.need(isinstance(criteria,list) and criteria and len(criteria)==len(set(criteria)) and set(criteria)<=set(CRITERIA) and {'information_readability','visual_identity'}<=set(criteria),'T13 criteria require readable information and protected identity')
        source=row['source']
        if source is None:
            K.need(row['basis']!='observed','Observed T13 study requires protected source pixels')
            continue
        K.fields(source,('image','crop','view','points','ratios'),('comparison',));K.need(src['mode'] in ('reference','hybrid') and source['image'] in src['reference_evidence'],'T13 source must be a registered reference image')
        K.need(Path(source['image']).suffix.lower() in ('.png','.jpg','.jpeg','.webp'),'T13 requires decoded source image')
        crop_rect(source['crop']);K.text(source['view'],'comparable source view')
        pts=L._points(source['points']);ratios=source['ratios'];K.need(isinstance(ratios,list) and 1<=len(ratios)<=32,'T13 layout ratios required')
        if 'comparison' in source:
            from .surface_comparison import validate as validate_comparison
            validate_comparison(source['comparison'],pts)
        ids=set()
        for m in ratios:
            K.fields(m,('id','numerator','denominator','relative_tolerance'));K.text(m['id'],'T13 ratio');K.need(m['id'] not in ids,'Duplicate T13 ratio');ids.add(m['id'])
            for k in ('numerator','denominator'):
                v=m[k];K.need(isinstance(v,list) and len(v)==2 and v[0]!=v[1] and all(p in pts for p in v),'T13 ratios need known visible landmarks')
            K.need(type(m['relative_tolerance']) in (int,float) and 0<m['relative_tolerance']<=1,'Invalid T13 layout tolerance')
    K.need(sum(len(r['frames']) for r in studies.values())<=1024,'T13 review sample budget exceeded')
    return studies

def frames(d):return {f for r in d.get('surface_studies',{}).values() for f in r['frames']}

def template(d):
    return {k:{'frames':{str(f):{'crop':[],'points':{p:[] for p in r['source']['points']} if r['source'] else {},'observation':''} for f in r['frames']},
               'criteria':{c:{'status':'pending','observation':''} for c in r['criteria']}} for k,r in d.get('surface_studies',{}).items()}

def _crop(path,expected,rect):
    from PIL import Image
    import hashlib
    K.need(digest(path)==expected,'T13 evidence image changed')
    with Image.open(path) as im:
        K.need(im.format in ('PNG','JPEG','WEBP') and 0<im.width*im.height<=32_000_000,'Invalid T13 image')
        x,y,w,h=crop_rect(rect);a,b=im.size
        box=[round(x*a),round(y*b),round((x+w)*a),round((y+h)*b)]
        K.need(box[2]-box[0]>=8 and box[3]-box[1]>=8,'T13 crop is too small for inspection')
        crop=im.convert('RGB').crop(box)
    luma=crop.convert('L');hist=luma.histogram();n=crop.width*crop.height
    return {'size':list(crop.size),'crop_sha256':hashlib.sha256(crop.tobytes()).hexdigest(),'dark_fraction':sum(hist[:8])/n,'bright_fraction':sum(hist[248:])/n}

def assess(root,s,registered,rows):
    p=s['contract']['progressive'];d=p['design'];src=p['source'];studies=validate(d,src)
    K.need(isinstance(rows,dict) and set(rows)==set(studies),'Review every protected T13 surface study')
    if not studies:return {}
    source_root=Path(root) if src['mode']!='hybrid' else project(K.read(K.safe_file(root,'production.json'))['visual_project'])
    evidence={}
    for key,row in studies.items():
        v=K.fields(rows[key],('frames','criteria'));A.assess(v['criteria'],{c:row['purpose'] for c in row['criteria']})
        K.need(set(v['frames'])=={str(f) for f in row['frames']},'Incomplete T13 contextual picture review')
        source=row['source'];source_pixels=None
        if source:
            name=source['image'];source_pixels=_crop(K.safe_file(source_root,name),src['reference_evidence'][name],source['crop'])
        result={}
        for f in row['frames']:
            k=str(f);record=registered['samples'].get(k);K.need(record is not None,'T13 requires actual registered encoded frame: '+k)
            a=K.fields(v['frames'][k],('crop','points','observation'));A.observation(a['observation'],'T13 actual picture observation')
            pixels=_crop(K.safe_file(root,record['file']),record['sha256'],a['crop']);ratios={};comparison=None
            if source:
                ratios=L.ratios(source,source_pixels['size'],a['points'],pixels['size'])
                K.need(all(r['pass'] for r in ratios.values()),'T13 source layout tolerance not achieved: '+key+'/'+k)
                if 'comparison' in source:
                    from .surface_comparison import compare
                    comparison=compare(K.safe_file(source_root,source['image']),src['reference_evidence'][source['image']],source['crop'],source['points'],K.safe_file(root,record['file']),record['sha256'],a['crop'],a['points'],source['comparison'])
                    K.need(comparison['pass'],'T13 protected planar comparison failed: '+key+'/'+k)
            else:K.need(a['points']=={},'No invented source landmarks for authored content')
            result[k]={'candidate_sha256':record['sha256'],'crop':pixels,'ratios':ratios}
            if comparison is not None:result[k]['comparison']=comparison
        evidence[key]={'source':source_pixels,'frames':result,'study_sha256':K.canonical(row),'review_sha256':K.canonical(v)}
    return evidence
