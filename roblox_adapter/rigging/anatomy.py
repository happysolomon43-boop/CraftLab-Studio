"""Rig Anatomy: reviewed material, attachment and decal correspondence for character assembly.
Calibration is bound to the actual rig source and Blender control profile; it never guesses UVs.
"""
import math
from pathlib import Path
from reference_engine.common import read,write,digest,finite
from production_engine.workspace import reservation
from roblox_adapter.characters import starter_library as L
from roblox_adapter.rigging import starter_profile as P


def require(ok,msg):
    if not ok:raise ValueError(msg)


def target_id(target):
    return (target['object'],target['slot'],tuple(target['node']))


def normalized_box(box):
    require(isinstance(box,list) and len(box)==4 and all(finite(x) for x in box) and 0<=box[0]<box[2]<=1 and 0<=box[1]<box[3]<=1,'Invalid normalized UV rectangle')
    return box


def transform(matrix):
    require(isinstance(matrix,list) and len(matrix)==4 and all(isinstance(r,list) and len(r)==4 and all(finite(v) for v in r) for r in matrix),'Attachment transform must be a finite 4x4 matrix')
    require(matrix[3]==[0,0,0,1] and max(abs(matrix[i][3]) for i in range(3))<=100,'Invalid affine attachment translation')
    cols=[[matrix[i][j] for i in range(3)] for j in range(3)];norm=[math.sqrt(sum(x*x for x in c)) for c in cols]
    require(all(1e-4<=n<=100 for n in norm),'Attachment scale outside supported range')
    require(all(abs(sum(a*b for a,b in zip(cols[i],cols[j])))<=1e-5*norm[i]*norm[j] for i in range(3) for j in range(i)),'Attachment shear unsupported')
    a,b,c=cols;det=a[0]*(b[1]*c[2]-b[2]*c[1])-a[1]*(b[0]*c[2]-b[2]*c[0])+a[2]*(b[0]*c[1]-b[1]*c[0]);require(det>0,'Mirrored or singular attachment transform')
    return matrix


def validate(rig,review,library=None):
    p,h=P.get(rig,library)
    require(isinstance(review,dict) and {'reviewed','notes','profile_sha256','body_targets','face_uv','skin_targets','attachments'}<=set(review)<={'reviewed','notes','profile_sha256','body_targets','face_uv','skin_targets','attachments','omit_meshes','grips','feet','secondary_parts','portrait_target','native_uv_sha256'},'Invalid Rig Anatomy fields')
    require(review['reviewed'] is True and isinstance(review['notes'],str) and review['notes'].strip() and review['profile_sha256']==h['profile'],'Rig Anatomy requires reviewed current control calibration')
    evidence=p['probe'].get('anatomy_evidence');require(isinstance(evidence,dict) and set(evidence)=={'skin_sockets','uv_layers','bone_world'},'Rerun Starter probe with Rig Anatomy evidence')
    require(isinstance(evidence['skin_sockets'],list) and isinstance(evidence['uv_layers'],list) and isinstance(evidence['bone_world'],dict),'Invalid measured anatomy evidence')
    uv_slots={(x['object'],x['slot']) for x in evidence['uv_layers'] if type(x.get('loops')) is int and x['loops']>0 and isinstance(x.get('bounds'),list) and len(x['bounds'])==4 and all(finite(v) for v in x['bounds']) and x['bounds'][0]<x['bounds'][2] and x['bounds'][1]<x['bounds'][3]}
    image_nodes={target_id(t) for t in p['probe']['image_nodes']}
    face=review.get('portrait_target',p['review']['face_target'])
    require(isinstance(face,dict) and set(face)=={'object','slot','node'} and target_id(face) in image_nodes,
            'Reviewed facial image node required')
    require(isinstance(review['body_targets'],list) and 1<=len(review['body_targets'])<=32,'At least one reviewed wardrobe material target required')
    require((face['object'],face['slot']) in uv_slots,'No measured UVs for reviewed portrait target')
    seen={target_id(face)}
    for row in review['body_targets']:
        require(isinstance(row,dict) and set(row) in (
            {'target','size','patches'}, {'target','size','geometry_map'}, {'target','size','skin_fill'},
        ),'Invalid body texture mapping')
        t=target_id(row['target']);require(t in image_nodes and t not in seen,'Unknown or duplicate body material target');seen.add(t);require(t[:2] in uv_slots,'No measured UVs for wardrobe material target')
        size=row['size'];require(isinstance(size,list) and len(size)==2 and all(type(x) is int and 64<=x<=4096 for x in size),'Invalid wardrobe texture size')
        if 'skin_fill' in row:
            require(row['skin_fill'] is True and t[:2]==target_id(face)[:2],
                    'Skin fill requires the reviewed portrait surface')
            continue
        if 'geometry_map' in row:
            require(isinstance(review.get('native_uv_sha256'),str) and len(review['native_uv_sha256'])==64,
                    'Wardrobe geometry maps require a source UV fingerprint')
            geometry_map(rig,row,library)
            continue
        patches=row['patches'];require(isinstance(patches,list) and 1<=len(patches)<=64,'Missing UV patches')
        dest=[]
        for patch in patches:
            require(isinstance(patch,dict) and set(patch)=={'source','destination','rotation','flip_x'},'Invalid UV patch fields')
            normalized_box(patch['source']);b=normalized_box(patch['destination']);require(type(patch['rotation']) is int and patch['rotation'] in (0,90,180,270) and type(patch['flip_x']) is bool,'Invalid UV patch orientation')
            require(not any(max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3]) for a in dest),'Overlapping destination UV patches');dest.append(b)
    normalized_box(review['face_uv'])
    skin=review['skin_targets'];require(isinstance(skin,list) and len(skin)<=16 and (skin or any(r.get('skin_fill') for r in review['body_targets'])),'Reviewed skin socket or portrait skin fill required')
    for row in skin:
        require(isinstance(row,dict) and set(row)=={'object','slot','node','socket'} and row['object'] in p['probe']['visible_meshes'] and type(row['slot']) is int and row['slot']>=0 and isinstance(row['node'],list) and row['node'] and all(isinstance(n,str) and n for n in row['node']) and isinstance(row['socket'],str) and row['socket'],'Invalid reviewed skin socket')
        require(row in evidence['skin_sockets'],'Reviewed skin socket not in measured probe')
    omitted=review.get('omit_meshes',[]);require(isinstance(omitted,list) and all(isinstance(n,str) for n in omitted) and len(omitted)==len(set(omitted)) and set(omitted)<set(p['probe']['visible_meshes']),'Invalid reviewed omitted source meshes')
    require(not set(omitted)&({x[0] for x in seen}|{x['object'] for x in skin}),'Cannot omit mapped skin, portrait or wardrobe surface')
    attachments=review['attachments'];require(isinstance(attachments,dict) and set(attachments)<=set(L.PRIMARY),'Unknown native attachment region')
    for part,row in attachments.items():
        require(isinstance(row,dict) and set(row)=={'bone','matrix','categories'} and row['bone'] in set(p['primary'].values())|set(p['extra'].values()),'Attachment bone is not a calibrated control')
        require(row['bone'] in evidence['bone_world'],'Missing measured attachment bone matrix');transform(evidence['bone_world'][row['bone']]);transform(row['matrix']);cats=row['categories'];require(isinstance(cats,list) and cats and len(cats)==len(set(cats)) and set(cats)<={'hair','identity','accessory','clothing'},'Invalid reviewed attachment categories')
    if "grips" in review:
        from roblox_adapter.rigging.contact_craft import validate_grips
        validate_grips(review["grips"],p)
    if "feet" in review:
        from roblox_adapter.rigging.contact_craft import validate_feet
        validate_feet(review["feet"],p)
    if "secondary_parts" in review:
        from roblox_adapter.rigging.component_dynamics import validate_parts
        validate_parts(review["secondary_parts"],review)
    return p,h


def native_uv_sha256(parts):
    import hashlib,json
    geometry={name:[part['uvs'],part['faces']] for name,part in parts.items() if name!='Head'}
    return hashlib.sha256(json.dumps(geometry,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def geometry_map(rig,row,library=None):
    from reference_engine.common import identifier
    lib,_=L.manifest(library)
    identifier(rig)
    ref=row['geometry_map']
    require(isinstance(ref,dict) and set(ref)=={'part','sha256'} and ref['part'] in L.PRIMARY
            and ref['part']!='Head','Invalid wardrobe geometry map reference')
    part=ref['part'].lower().replace(' ','_')
    folder=lib/'anatomy_maps'/rig
    path=folder/(part+'.png')
    require(not any(p.is_symlink() for p in (path,folder,folder.parent))
            and path.is_file() and path.stat().st_size<=16*1024*1024 and digest(path)==ref['sha256'],
            'Wardrobe geometry map missing or changed')
    return path


def register(rig,review,library=None):
    validate(rig,review,library);lib,_=L.manifest(library);folder=lib/'anatomy';folder.mkdir(exist_ok=True);path=folder/(rig+'.json')
    with reservation(folder/('.'+rig+'.lock')):
        require(not path.exists(),'Anatomy already registered; use a new reviewed private library revision')
        write(path,{'schema':'rig-anatomy/v1','rig':rig,'review':review})
    return path


def get(rig,library=None):
    lib,_=L.manifest(library);path=lib/'anatomy'/(rig+'.json');require(path.is_file() and not path.is_symlink() and not path.parent.is_symlink(),'Rig needs reviewed anatomy: '+rig)
    doc=read(path);require(doc.get('schema')=='rig-anatomy/v1' and doc.get('rig')==rig,'Invalid rig anatomy')
    p,h=validate(rig,doc['review'],library);return doc['review'],{**h,'anatomy':digest(path)}


def channels(profile):
    """Semantic local rotation channels, not source-specific IK goals."""
    semantic={'Uppertorso':'torso.upper','Lowerarm':'elbow','Lowerleg':'knee','Hand':'wrist','Foot':'ankle','Toe':'toe','Finger1':'finger.1','Finger2':'finger.2','Thumb1':'thumb.1','Thumb2':'thumb.2','Pointer1':'index.1','Pointer2':'index.2','Middle1':'middle.1','Middle2':'middle.2','Pinkie1':'little.1','Pinkie2':'little.2'}
    out={}
    for name in profile['extra']:
        base,sep,side=name.partition('.')
        if base in semantic:out[semantic[base]+('.left' if side=='L' else '.right' if side=='R' else '')]=name
    return out
