"""Opt-in physically based surface enhancement. Preserve image albedo and face decals by default."""
from fnmatch import fnmatchcase
from .config import asset_path

PRESETS={
 'water':dict(roughness=.08,metallic=0,transmission=1,ior=1.333,scale=3,bump=.055),
 'glass':dict(roughness=.07,metallic=0,transmission=1,ior=1.45,scale=20,bump=0),
 'metal':dict(roughness=.28,metallic=.85,transmission=0,ior=1.45,scale=25,bump=.025),
 'fabric':dict(roughness=.79,metallic=0,transmission=0,ior=1.45,scale=95,bump=.035),
 'wood':dict(roughness=.48,metallic=0,transmission=0,ior=1.45,scale=7,bump=.045),
 'concrete':dict(roughness=.82,metallic=0,transmission=0,ior=1.45,scale=22,bump=.045),
 'wet':dict(roughness=.20,metallic=0,transmission=0,ior=1.45,scale=12,bump=.022),
 'plastic':dict(roughness=.38,metallic=0,transmission=0,ior=1.46,scale=30,bump=0),
}
def choose(name,p):
    for r in p['rules']:
        if fnmatchcase(name.lower(),r['match'].lower()): return r
    if not p['auto']: return None
    # Do not guess glass vs opaque windows, or replace avatar face/body textures.
    tokens=name.lower().replace('-','_').split('_')
    for kind,names in [('water',('water','poolwater')),('glass',('glass',)),('metal',('metal','steel','chrome')),('fabric',('fabric','cloth','denim')),('wood',('wood','timber')),('concrete',('concrete','cement'))]:
        if any(t in names for t in tokens): return {'kind':kind}
    return None

def apply(bpy,p,report):
    used=[]; counts=[0]*len(p['rules'])
    for mat in list(bpy.data.materials):
        rule=choose(mat.name,p)
        if not rule: continue
        if mat.get("studio_native_preserve_material",False):
            if rule in p["rules"]:raise ValueError("Revise the native material before applying a cinematic replacement: "+mat.name)
            continue
        if mat.get('studio_architectural_finish',False) and rule not in p['rules']:continue
        if mat.get('studio_fabricated_surface',False):
            if rule not in p['rules']: continue  # authored surface properties are not semantic guesses
            if mat.get('studio_fabricated_artwork',False) and 'color' in rule:
                raise ValueError('Cinematic color replacement would erase fabricated artwork: '+mat.name)
        if not mat.use_nodes: continue
        tree=mat.node_tree; n=tree.nodes; link=tree.links.new; bs=next((x for x in n if x.type=='BSDF_PRINCIPLED'),None)
        if bs is None: continue
        if rule in p['rules']: counts[p['rules'].index(rule)]+=1
        opts={**PRESETS[rule['kind']],**rule}
        def set_input(k,v,replace=False):
            sock=bs.inputs[k]
            if sock.is_linked:
                if not replace: return
                for existing in list(sock.links): tree.links.remove(existing)
            sock.default_value=v
        for k in ('Roughness','Metallic','IOR','Transmission Weight'):
            key={'Transmission Weight':'transmission'}.get(k,k.lower()); set_input(k,opts[key],replace=(key in rule or rule['kind'] in ('glass','water')))
        if 'color' in rule:
            vals=[int(rule['color'][i:i+2],16)/255 for i in (1,3,5)]; col=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in vals]; set_input('Base Color',(*col,1),replace=True)
        if rule['kind']=='fabric' and bs.inputs.get('Sheen Weight'): set_input('Sheen Weight',.15)
        if rule['kind']=='wet' and bs.inputs.get('Coat Weight'): set_input('Coat Weight',.35); set_input('Coat Roughness',.12)
        if rule['kind'] in ('glass','water') and hasattr(mat,'use_raytrace_refraction'): mat.use_raytrace_refraction=True
        def tex(key):
            t=n.new('ShaderNodeTexImage'); t.image=bpy.data.images.load(str(asset_path(rule[key])),check_existing=False); t.image.colorspace_settings.name='Non-Color'; return t
        if 'roughness_map' in rule: link(tex('roughness_map').outputs['Color'],bs.inputs['Roughness'])
        normal=None
        if 'normal' in rule:
            nm=n.new('ShaderNodeNormalMap'); link(tex('normal').outputs['Color'],nm.inputs['Color']); normal=nm.outputs['Normal']
        elif bs.inputs['Normal'].is_linked: normal=bs.inputs['Normal'].links[0].from_socket
        if opts['bump']>0:
            if rule['kind']=='water':
                coords=n.new('ShaderNodeTexCoord'); wave=n.new('ShaderNodeTexWave'); wave.wave_type='RINGS'; wave.rings_direction='Z'; wave.inputs['Scale'].default_value=opts['scale']; wave.inputs['Distortion'].default_value=3.; link(coords.outputs['Object'],wave.inputs['Vector']); height=wave.outputs['Color']
            else:
                noise=n.new('ShaderNodeTexNoise'); noise.inputs['Scale'].default_value=opts['scale']; noise.inputs['Detail'].default_value=2.0; height=noise.outputs['Fac']
            bump=n.new('ShaderNodeBump'); bump.inputs['Strength'].default_value=.3; bump.inputs['Distance'].default_value=opts['bump']; link(height,bump.inputs['Height']);
            if normal is not None: link(normal,bump.inputs['Normal'])
            normal=bump.outputs['Normal']
        if normal is not None: link(normal,bs.inputs['Normal'])
        used.append({'name':mat.name,'kind':rule['kind']})
    report['materials']=used
    for rule,count in zip(p['rules'],counts):
        if not count: report['warnings'].append('No material matched rule '+rule['match'])
