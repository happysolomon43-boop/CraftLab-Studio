"""Private Starter Rig installation; never install bundled Python or redistribute assets."""
from pathlib import Path
import hashlib, math, os, re, shutil, tempfile, zipfile
from reference_engine.common import ROOT, digest, read, write, identifier, finite
from production_engine.workspace import reservation

LIB=ROOT/'assets'/'private_starter'
RIGS={
 'blocky':('Starter_Blocky_Rig.blend','Starter Blocky Rig','Blocky Rig'),
 'robloxian_2':('Starter_2.0_Rig.blend','Starter 2.0 Rig','Starter 2.0 Rig'),
 'boy':('Starter_Boy_Rig.blend','Starter Boy Rig','Starter Boy Rig'),
 'girl':('Starter_Girl_Rig.blend','Starter Girl Rig','Starter Girl Rig'),
 'man':('Starter_Man_Rig.blend','Starter Man Rig','Starter Man Rig'),
 'woman':('Starter_Woman_Rig.blend','Starter Woman Rig','Starter Woman Rig'),
 'superhero':('Starter_Superhero_Rig.blend','Starter Superhero Rig','Starter Superhero Rig'),
}
PRIMARY={'Torso':'Lowertorso','Head':'Head','Left Arm':'Upperarm.L','Right Arm':'Upperarm.R','Left Leg':'Upperleg.L','Right Leg':'Upperleg.R'}
EXTRA={n:n for n in ('Uppertorso',*(f'{name}.{side}' for side in ('L','R') for name in ('Lowerarm','Lowerleg','Hand','Foot','Toe','Finger1','Finger2','Thumb1','Thumb2','Pointer1','Pointer2','Middle1','Middle2','Pinkie1','Pinkie2')))}
def switch_controls(rig):
    if rig not in RIGS:raise ValueError('Unknown starter rig')
    result=[]
    for side in ('L','R'):
        label='Left' if side=='L' else 'Right'
        arm=f'{label} Arm Settings' if rig in ('man','woman') else f'Arm Settings.{side}'
        leg=f'{label} Leg Settings' if rig in ('man','woman') else f'{"Leg" if rig=="blocky" else "Foot"} Settings.{side}'
        result.extend([(arm,'IK/FK Switch','Lowerarm.'+side),(leg,'IK/FK Switch','Lowerleg.'+side)])
    if rig!='blocky':
        for side in ('L','R'):
            label='Left' if side=='L' else 'Right'
            result.append((f'{label} Leg Settings' if rig in ('man','woman') else f'Foot Settings.{side}','ToeIK','Toe.'+side))
    return result

# Name tags are suggestions only; no visual expression classification is claimed.
TAGS={'happy':('happy','smile','grin','joy','laugh','cheer'), 'sad':('sad','sorrow','frown','anguish'), 'angry':('angry','rage','furious','mad'), 'shock':('shock','surprise','aghast'), 'cry':('cry','tear','sob'), 'worried':('worry','worried','nervous'), 'sleep':('sleep','tired','yawn'), 'confused':('confused','confusion','puzzled'), 'fear':('fear','scared','terrified'), 'neutral':('neutral','normal','classic')}

def face_id(member):
    name=Path(member).stem
    slug=re.sub(r'[^a-z0-9]+','_',name.lower()).strip('_')[:40] or 'face'
    return 'face_'+slug+'_'+hashlib.sha256(member.encode()).hexdigest()[:12]

def tags(name):
    words=set(re.findall(r'[a-z]+',name.lower()))
    return sorted(k for k,terms in TAGS.items() if words.intersection(terms))

def install_packs(rigs,faces,*,private=False,library=None):
    from roblox_adapter.characters.external_pack import inspect,checked_members
    if private is not True:raise ValueError('Explicit private-use authorization required')
    lib=Path(library or LIB);rp=inspect(rigs);fp=inspect(faces)
    rows={Path(x['member']).name:x for x in rp['assets'] if x['kind']=='blend_rig_candidate'}
    if set(rows)!={x[0] for x in RIGS.values()} or len(rp['assets'])!=7:raise ValueError('Expected exact seven Starter Rig filenames')
    if not fp['assets'] or any(x['kind']!='face_png' for x in fp['assets']):raise ValueError('Expected a face PNG collection')
    lib.parent.mkdir(parents=True,exist_ok=True)
    with reservation(lib.parent/('.'+lib.name+'.lock')):
        if lib.exists():raise ValueError('Private collection already installed; do not overwrite')
        stage=Path(tempfile.mkdtemp(prefix='.starter-',dir=lib.parent))
        try:
            (stage/'rigs').mkdir();(stage/'faces').mkdir();(stage/'profiles').mkdir()
            entries={};fentries={}
            def put(z,row,path):
                raw=z.read(row['member'])
                if hashlib.sha256(raw).hexdigest()!=row['sha256']:raise ValueError('Source changed')
                (stage/path).write_bytes(raw)
            with zipfile.ZipFile(rigs) as z:
                checked_members(z)
                for k,(filename,col,arm) in RIGS.items():
                    row=rows[filename];path=f'rigs/{k}.blend';put(z,row,path)
                    entries[k]={'file':path,'sha256':row['sha256'],'member':row['member'],'collection':col,'armature_candidate':arm,'status':'requires_blender_calibration'}
            with zipfile.ZipFile(faces) as z:
                checked_members(z)
                for row in fp['assets']:
                    k=face_id(row['member']);name=Path(row['member']).stem;path=f'faces/{k}.png'
                    if k in fentries:raise ValueError('Duplicate face ID')
                    put(z,row,path);fentries[k]={'file':path,'sha256':row['sha256'],'member':row['member'],'name':name,'size':row['size'],'alpha':row['alpha'],'suggested_tags':tags(name),'classification':'filename_only_unreviewed'}
            if digest(rigs)!=rp['source_sha256'] or digest(faces)!=fp['source_sha256']:raise ValueError('Pack changed during installation')
            m={'schema':'private-starter-library/v1','private_only':True,'redistribution_authorized':False,'rig_source_sha256':rp['source_sha256'],'face_source_sha256':fp['source_sha256'],'rig_rights':rp['documentation'],'face_rights':'User-supplied; independent rights not verified. Private use only.','rigs':entries,'faces':fentries}
            write(stage/'manifest.json',m);stage.rename(lib)
        finally:
            if stage.exists():shutil.rmtree(stage)
    return {'library':str(lib),'rigs':len(entries),'faces':len(fentries),'private_only':True,'calibrated':0}

def manifest(library=None):
    lib=Path(library or LIB)
    if lib.is_symlink() or (lib/'manifest.json').is_symlink():raise ValueError('Linked private library')
    m=read(lib/'manifest.json')
    if m.get('schema')!='private-starter-library/v1' or m.get('private_only') is not True or m.get('redistribution_authorized') is not False or set(m['rigs'])!=set(RIGS):raise ValueError('Invalid private rig library')
    return lib,m

def asset(kind,name,library=None):
    identifier(name);lib,m=manifest(library)
    if kind not in ('rigs','faces') or name not in m[kind]:raise ValueError('Unknown private asset '+name)
    row=m[kind][name];ext='.blend' if kind=='rigs' else '.png';expected=f'{kind}/{name}{ext}'
    if row['file']!=expected:raise ValueError('Unexpected private asset path')
    p=lib/expected
    if p.parent.is_symlink() or p.is_symlink() or not p.is_file() or digest(p)!=row['sha256']:raise ValueError('Private asset changed: '+name)
    return p,row

def catalog(library=None,query=''):
    lib,m=manifest(library);q=query.casefold()
    rigs=[{'id':k,**r,'profile_installed':(lib/'profiles'/f'{k}.json').is_file()} for k,r in m['rigs'].items()]
    reviewed={}
    if (lib/'portrait_catalog.json').is_file():
        from character_engine.portrait_collection import catalog as portrait_catalog
        reviewed={r['id']:r for r in portrait_catalog(library=lib)}
    entries=[{'id':k,**r,**reviewed.get(k,{})} for k,r in m['faces'].items()]
    return {'private_only':True,'rigs':[r for r in rigs if q in str(r).casefold()], 'faces':[r for r in entries if q in str(r).casefold()]}

def audit(library=None):
    lib,m=manifest(library)
    for k in ('rigs','faces'):
        for n in m[k]:asset(k,n,lib)
    result={'rigs':len(m['rigs']),'faces':len(m['faces']),'verified':True,'private_only':True}
    if (lib/'portrait_catalog.json').is_file():
        from character_engine.portrait_collection import audit as portrait_audit
        result['portrait_collection']=portrait_audit(lib)
    return result


def face_sheets(output,library=None):
    """Make local contact sheets with installed visual review labels where available."""
    from PIL import Image,ImageDraw,ImageFont
    lib,m=manifest(library);dest=Path(output).resolve();dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists():raise ValueError('Choose an unused review directory')
    stage=Path(tempfile.mkdtemp(prefix='.face-review-',dir=dest.parent));rows=[];pages=[]
    try:
        entries=sorted(m['faces'].items(),key=lambda x:(x[1]['name'].casefold(),x[0]));font=ImageFont.load_default();reviewed={}
        if (lib/'portrait_catalog.json').is_file():
            from character_engine.portrait_collection import catalog as portrait_catalog
            reviewed={r['id']:r for r in portrait_catalog(library=lib)}
        for offset in range(0,len(entries),48):
            page=offset//48+1;canvas=Image.new('RGB',(8*152,6*168+42),(242,244,247));draw=ImageDraw.Draw(canvas)
            draw.text((12,12),f'Private face review | Sheet {page} | '+('2D reviewed; Blender acceptance pending' if reviewed else 'visual labels not approved'),fill=(30,38,48),font=font)
            for local,(key,row) in enumerate(entries[offset:offset+48]):
                idx=offset+local+1;x=(local%8)*152;y=42+(local//8)*168;path,_=asset('faces',key,lib)
                with Image.open(path) as src:
                    img=src.convert('RGBA');img.thumbnail((132,132),Image.Resampling.LANCZOS);tile=Image.new('RGBA',(142,140),(224,190,153,255));tile.alpha_composite(img,((142-img.width)//2,(140-img.height)//2));canvas.paste(tile.convert('RGB'),(x+5,y))
                draw.text((x+6,y+143),f'{idx:03d}  {row["name"][:19]}',fill=(30,38,48),font=font)
                rows.append({'index':idx,'id':key,'name':row['name'],'sheet':page,'sha256':row['sha256'],'reviewed':key in reviewed,**({'expression':reviewed[key]['expression'],'style':reviewed[key]['style'],'mode':reviewed[key]['mode']} if key in reviewed else {})})
            filename=f'faces_{page:02d}.png';canvas.save(stage/filename);pages.append({'file':filename,'sha256':digest(stage/filename)})
        write(stage/'index.json',{'schema':'private-face-review/v1','private_only':True,'pages':pages,'faces':rows});stage.rename(dest)
    finally:
        if stage.exists():shutil.rmtree(stage)
    return {'directory':str(dest),'pages':len(pages),'faces':len(rows),'private_only':True,'reviewed':len(reviewed)}
