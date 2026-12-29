"""Strict JSON configuration, resolved identically by script and reference workflows."""
from copy import deepcopy
from pathlib import Path
import json, math, re

from studio_core.types import FORMAT_PROFILES, parse_resolution, resolve_format_profile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PREVIEW_RESOLUTION = '1280x720'
DEFAULT_FINAL_RESOLUTION = '1920x1080'
PREVIEW_RESOLUTION = DEFAULT_PREVIEW_RESOLUTION
FINAL_RESOLUTION = DEFAULT_FINAL_RESOLUTION

def production_resolution(settings, quality):
    """Resolve production resolution honoring explicit overrides and named format profiles."""
    if quality not in ('preview','final'): fail('invalid production quality')
    value=settings.get(quality+'_resolution')
    if value is not None:
        return resolution(value)
    fmt=settings.get('format')
    if fmt is not None:
        prof=resolve_format_profile(fmt,quality=quality)
        return f"{prof['width']}x{prof['height']}"
    return DEFAULT_PREVIEW_RESOLUTION if quality=='preview' else DEFAULT_FINAL_RESOLUTION

PROFILES = ('standard', 'cinematic', 'ultra')
GRADES = {
    'neutral': dict(exposure=0., saturation=1., contrast=0., warmth=0., bloom=.08, vignette=0.),
    'balanced': dict(exposure=0., saturation=1.04, contrast=.035, warmth=.025, bloom=.12, vignette=.07),
    'emotional': dict(exposure=.12, saturation=1.02, contrast=.025, warmth=.09, bloom=.16, vignette=.09),
    'horror': dict(exposure=-.25, saturation=.85, contrast=.08, warmth=-.09, bloom=.08, vignette=.15),
    'action': dict(exposure=0., saturation=1.08, contrast=.07, warmth=.025, bloom=.12, vignette=.06),
    'comedy': dict(exposure=.18, saturation=1.08, contrast=.015, warmth=.04, bloom=.1, vignette=.025),
}
DEFAULT = dict(profile='standard', device='auto', backend='auto', format=None, preview_samples=None, final_samples=None,
               preview_resolution=None, final_resolution=None, view_transform=None, adaptive_threshold=.02, denoise=True, motion_blur=None, grade='neutral', grade_adjust={},
               lighting={'rig':'none','strength':1.,'softness':1.,'ambient_multiplier':1.,'sun_multiplier':1.,'hdri':None,'hdri_strength':.5,'hdri_rotation':0.,'volume_density':0.,'volume_bounds':None,'lights':[]},
               camera={'smooth_frames':0,'focus_mode':'native','focus_actor':None,'focus_offset':[0.,0.,0.], 'focus_landmark':None, 'focus_point':None,'focus_keys':[], 'focus_smooth_frames':0,'aperture':None,'blades':7,'focal_length':None,'sensor_preset':'full_frame','sensor_width_mm':36.0,'sensor_height_mm':24.0,'sensor_fit':'AUTO','axis_tol_deg':12.0,'collision':'legacy','collision_margin':.5,'max_dolly_fraction':.2,'frame_subjects':[],'frame_margin':.1,'max_reframe_degrees':0.},
               materials={'auto':False,'rules':[]})

def fail(msg): raise ValueError('Cinematic configuration: '+msg)
def number(v, lo, hi, label):
    if isinstance(v,bool) or not isinstance(v,(float,int)) or not math.isfinite(v) or not lo<=v<=hi: fail(f'{label} must be between {lo} and {hi}')
    return v

def integer(v,lo,hi,label):
    if type(v) is not int: fail(f'{label} must be an integer')
    return number(v,lo,hi,label)

def enum(v, choices, label):
    if not isinstance(v,str) or v not in choices: fail(f'{label} must be one of {list(choices)}')

def boolean(v,label):
    if type(v) is not bool: fail(f'{label} must be boolean')

def vector(v,n,lo,hi,label):
    if not isinstance(v,list) or len(v)!=n: fail(f'{label} must contain {n} numbers')
    for x in v: number(x,lo,hi,label)

def mapping(v, keys, label):
    if not isinstance(v,dict): fail(label+' must be an object')
    if set(v)-set(keys): fail(f'{label} unknown fields: {sorted(set(v)-set(keys))}')

def color(v,label):
    if not isinstance(v,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',v): fail(label+' must be #RRGGBB')

def asset_path(v):
    if not isinstance(v,str) or not v: fail('asset path must be a nonempty relative path')
    p=Path(v)
    if p.is_absolute() or '..' in p.parts or not (ROOT/p).resolve().is_relative_to(ROOT): fail('asset path must stay inside project')
    p=(ROOT/p).resolve()
    if not p.is_file(): fail(f'asset missing: {v}')
    return p

def merge(base, patch):
    out=deepcopy(base)
    for k,v in patch.items():
        if isinstance(v,dict) and isinstance(out.get(k),dict): out[k]=merge(out[k],v)
        else: out[k]=deepcopy(v)
    return out

def validate_patch(p):
    mapping(p, DEFAULT, 'settings')
    for k in ('lighting','camera','materials'): 
        if k in p: mapping(p[k],DEFAULT[k],k)
    if 'grade_adjust' in p: mapping(p['grade_adjust'],GRADES['neutral'],'grade_adjust')

def resolve(patch=None, override=None):
    patch={} if patch is None else patch; override={} if override is None else override
    validate_patch(patch); validate_patch(override)
    p=merge(merge(DEFAULT,patch),override)
    if p['profile']!='standard':
        if 'grade' not in patch and 'grade' not in override: p['grade']='balanced'
        if 'auto' not in patch.get('materials',{}) and 'auto' not in override.get('materials',{}): p['materials']['auto']=True
        if 'softness' not in patch.get('lighting',{}) and 'softness' not in override.get('lighting',{}): p['lighting']['softness']=1.25
    enum(p['profile'],PROFILES,'profile'); enum(p['device'],('auto','cpu','gpu'),'device'); enum(p['backend'],('auto','eevee','cycles'),'backend')
    for k in ('preview_samples','final_samples'):
        if p[k] is not None: integer(p[k],1,4096,k)
    for k in ('preview_resolution','final_resolution'):
        if p[k] is not None: resolution(p[k])
    if p['view_transform'] is not None: enum(p['view_transform'],('Standard','AgX','Filmic'),'view_transform')
    number(p['adaptive_threshold'],.001,1.,'adaptive_threshold'); boolean(p['denoise'],'denoise')
    if p['motion_blur'] is not None: number(p['motion_blur'],0.,1.,'motion_blur')
    enum(p['grade'],GRADES,'grade')
    for k,v in p['grade_adjust'].items(): number(v,*dict(exposure=(-3,3),saturation=(0,2),contrast=(-.5,.5),warmth=(-.4,.4),bloom=(0,1),vignette=(0,.6))[k],k)
    l=p['lighting']; enum(l['rig'],('none','portrait','soft','dramatic','rim'),'lighting.rig')
    for k in ('strength','ambient_multiplier','sun_multiplier'): number(l[k],0,8,k)
    number(l['softness'],.1,5,'softness'); number(l['hdri_strength'],0,8,'hdri_strength'); number(l['hdri_rotation'],-360,360,'hdri_rotation'); number(l['volume_density'],0,.1,'volume_density')
    if l['hdri'] is not None:
        if asset_path(l['hdri']).suffix.lower() not in ('.hdr','.exr'): fail('HDRI must be .hdr or .exr')
    if p['backend']=='eevee' and p['device']=='cpu': fail('EEVEE cannot be selected with CPU-only device')
    if l['volume_density']>0 and l['volume_bounds'] is None: fail('volume_density requires explicit volume_bounds (center + size)')
    if l['volume_bounds'] is not None:
        mapping(l['volume_bounds'],('center','size'),'volume_bounds'); vector(l['volume_bounds'].get('center'),3,-10000,10000,'volume.center'); vector(l['volume_bounds'].get('size'),3,.01,1000,'volume.size')
    if not isinstance(l['lights'],list): fail('lights must be a list')
    for light in l['lights']:
        mapping(light,('name','type','position','target','power','color','size','keys'),'light')
        if 'name' in light and (not isinstance(light['name'],str) or not light['name']): fail('light.name must be nonempty')
        enum(light.get('type'),('area','point','spot'),'light.type'); vector(light.get('position'),3,-10000,10000,'light.position'); number(light.get('power'),0,1000000,'light.power'); color(light.get('color','#ffffff'),'light.color'); number(light.get('size',1),.01,100,'light.size')
        if light['type']!='point': vector(light.get('target'),3,-10000,10000,'light.target')
        if 'keys' in light:
            if not isinstance(light['keys'],list): fail('light.keys must be a list')
            previous=0
            for key in light['keys']:
                mapping(key,('frame','position','target','power','color','size'),'light key')
                frame=integer(key.get('frame'),1,10000000,'light.frame')
                if frame<=previous: fail('light keys must be increasing after frame 0')
                previous=frame
                if len(key)<2: fail('light key requires a changed channel')
                for k in ('position','target'):
                    if k in key: vector(key[k],3,-10000,10000,'light.'+k)
                if 'target' in key and light['type']=='point': fail('point lights cannot target')
                if 'power' in key: number(key['power'],0,1000000,'light.power')
                if 'size' in key: number(key['size'],.01,100,'light.size')
                if 'color' in key: color(key['color'],'light.color')
    c=p['camera']; integer(c['smooth_frames'],0,15,'smooth_frames'); integer(c['focus_smooth_frames'],0,30,'focus_smooth_frames')
    enum(c['focus_mode'],('native','off','target','actor','point','keys'),'focus_mode')
    if c['focus_mode']=='actor' and (not isinstance(c['focus_actor'],str) or not c['focus_actor']): fail('actor focus requires focus_actor')
    vector(c['focus_offset'],3,-100,100,'focus_offset')
    if c['focus_landmark'] is not None: enum(c['focus_landmark'],('head','eyes','chest','feet'),'focus_landmark')
    if c['focus_mode']=='point' or c['focus_point'] is not None: vector(c['focus_point'],3,-10000,10000,'focus_point')
    if not isinstance(c['focus_keys'],list): fail('focus_keys must be a list')
    last=-1
    for key in c['focus_keys']:
        mapping(key,('frame','distance','aperture'),'focus key'); f=integer(key.get('frame'),0,10000000,'focus.frame')
        if f<=last: fail('focus keys must be strictly increasing')
        last=f; number(key.get('distance'),.01,100000,'focus.distance')
        if 'aperture' in key: number(key['aperture'],.1,64,'focus.aperture')
    if c['focus_mode']=='keys' and (not c['focus_keys'] or c['focus_keys'][0]['frame']!=0): fail('focus keys need a key at frame 0')
    if c['aperture'] is not None: number(c['aperture'],.1,64,'aperture')
    integer(c['blades'],0,16,'blades')
    if c['blades'] in (1,2): fail('blades must be zero or at least three')
    if c['focal_length'] is not None: number(c['focal_length'],5,300,'focal_length')
    enum(c['sensor_preset'],('full_frame','super35','custom'),'sensor_preset')
    enum(c['sensor_fit'],('AUTO','HORIZONTAL','VERTICAL'),'sensor_fit')
    if c['sensor_preset']=='super35':
        pcam=patch.get('camera',{}); ocam=override.get('camera',{})
        if 'sensor_width_mm' not in pcam and 'sensor_width_mm' not in ocam: c['sensor_width_mm']=24.89
        if 'sensor_height_mm' not in pcam and 'sensor_height_mm' not in ocam: c['sensor_height_mm']=18.66
    number(c['sensor_width_mm'],1.0,200.0,'sensor_width_mm')
    number(c['sensor_height_mm'],1.0,200.0,'sensor_height_mm')
    number(c['axis_tol_deg'],0.0,90.0,'axis_tol_deg')
    enum(c['collision'],('legacy','warn','dolly'),'collision'); number(c['collision_margin'],.05,5,'collision_margin'); number(c['max_dolly_fraction'],0,.8,'max_dolly_fraction')
    if not isinstance(c['frame_subjects'],list) or any(not isinstance(x,str) or not x for x in c['frame_subjects']) or len(set(c['frame_subjects']))!=len(c['frame_subjects']): fail('frame_subjects must be unique actor names')
    number(c['frame_margin'],.0,.4,'frame_margin'); number(c['max_reframe_degrees'],0,20,'max_reframe_degrees')
    m=p['materials']; boolean(m['auto'],'materials.auto')
    if not isinstance(m['rules'],list): fail('materials.rules must be a list')
    for r in m['rules']:
        mapping(r,('match','kind','color','roughness','metallic','normal','roughness_map','scale','bump'),'material rule')
        if not isinstance(r.get('match'),str) or not r['match']: fail('material rule needs a glob match')
        enum(r.get('kind'),('water','glass','metal','fabric','wood','concrete','wet','plastic'),'material.kind')
        if 'color' in r: color(r['color'],'material.color')
        for k in ('roughness','metallic','bump'):
            if k in r: number(r[k],0,1,k)
        if 'scale' in r: number(r['scale'],.01,1000,'material.scale')
        for k in ('normal','roughness_map'):
            if k in r: asset_path(r[k])
    return p

def resolution(value):
    if isinstance(value,str) and value.strip() in FORMAT_PROFILES:
        return FORMAT_PROFILES[value.strip()]['final']
    try:
        w,h=parse_resolution(value)
    except ValueError as exc:
        fail(str(exc))
    return f'{w}x{h}'

def load_document(path, allowed_shots=None):
    path=Path(path)
    if not path.exists(): return {'version':1,'defaults':{},'shots':{}}
    doc=json.loads(path.read_text(encoding='utf-8')); mapping(doc,('version','defaults','shots'),'project')
    if type(doc.get('version')) is not int or doc.get('version')!=1: fail('project version must be 1')
    shots=doc.get('shots',{}); mapping(shots,shots.keys() if isinstance(shots,dict) else (),'shots')
    for key, value in shots.items():
        resolve(doc.get('defaults',{}),value)
        if {'preview_resolution','final_resolution'} & set(value): fail('resolution overrides belong in project defaults, not shots')
    resolve(doc.get('defaults',{}))
    if allowed_shots is not None and set(shots)-set(map(str,allowed_shots)): fail('unknown shot override(s): '+', '.join(sorted(set(shots)-set(map(str,allowed_shots)))))
    return doc

def load(path,shot=None):
    doc=load_document(path)
    return resolve(doc.get('defaults',{}),doc.get('shots',{}).get(str(shot),{}))

def plan(p, quality, samples, blur):
    p=resolve(p); enum(quality,('preview','final'),'quality')
    # A standard project with no override remains byte-for-byte on the original settings path.
    backend=p['backend'] if p['backend']!='auto' else ('cycles' if p['device']=='cpu' or p['profile']=='ultra' else 'eevee')
    defaults={'standard':samples,'cinematic':32 if quality=='preview' else 96,'ultra':48 if quality=='preview' else 128}
    if backend=='eevee' and p['device']=='cpu': fail('EEVEE cannot be selected with a CPU-only device; use Cycles')
    count=p[quality+'_samples'] or defaults[p['profile']]
    return dict(backend=backend,samples=count,blur=p['motion_blur'] if p['motion_blur'] is not None else (blur if p['profile']=='standard' else .25),grade=merge(GRADES[p['grade']],p['grade_adjust']))

def legacy(p): return p==resolve()


def resolved_style_block(settings, shot_style=None, asset_style=None):
    """Return canonical resolved StyleProfile dict without clamping resolution, exposure, or cadence."""
    from director_engine.creative.breakdown import resolve_style

    proj_style = settings.get('style_profile') if isinstance(settings, dict) else None
    if proj_style is None:
        proj_style = {'medium': 'realistic_3d', 'profile_id': f"style_{(settings or {}).get('profile', 'standard')}"}
    seq_style = settings.get('sequence_style') if isinstance(settings, dict) else None
    return resolve_style(proj_style, sequence_style=seq_style, shot_style=shot_style, asset_style=asset_style).to_dict()

