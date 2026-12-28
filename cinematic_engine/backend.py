"""Blender-only rendering integration. Required settings fail loudly; optional capabilities logged."""
from look_engine import color as look_color
from look_engine import lighting as look_lighting

from .config import asset_path, legacy

def eevee_engine(bpy):
    if (4, 2, 0) <= bpy.app.version < (5, 0, 0):
        return 'BLENDER_EEVEE_NEXT'
    return 'BLENDER_EEVEE'


def optional(obj,key,value,report):
    try: setattr(obj,key,value); return True
    except (AttributeError,TypeError,ValueError,RuntimeError) as e:
        report['warnings'].append(f'{key}: {e}'); return False

def configure(bpy,scene,p,job,quality,report):
    report.update(profile=p['profile'],backend=job['backend'],samples=job['samples'],blender=list(bpy.app.version),warnings=[],device='not_applicable')
    if legacy(p):
        report['device']='EEVEE graphics backend'; return
    backend=job['backend']; scene.render.engine='CYCLES' if backend=='cycles' else eevee_engine(bpy)
    scene.render.use_motion_blur=job['blur']>0
    if job['blur']>0:
        scene.render.motion_blur_shutter=job['blur']; optional(scene.render,'motion_blur_position','START',report)
    if backend=='cycles':
        cy=scene.cycles; cy.samples=job['samples']; cy.use_adaptive_sampling=True; cy.adaptive_threshold=p['adaptive_threshold']; cy.use_denoising=p['denoise']; cy.max_bounces=10; cy.diffuse_bounces=4; cy.glossy_bounces=4; cy.transmission_bounces=8; cy.transparent_max_bounces=8; cy.volume_bounces=2
        device='CPU'; selected=None
        if p['device']!='cpu':
            prefs=bpy.context.preferences.addons['cycles'].preferences
            import sys
            for kind in (('METAL',) if sys.platform=='darwin' else ('OPTIX','CUDA','HIP','ONEAPI')):
                try:
                    prefs.compute_device_type=kind; prefs.refresh_devices(); available=[d for d in prefs.devices if d.type==kind]
                    if available:
                        for d in prefs.devices: d.use=d.type==kind
                        selected=kind; device='GPU'; break
                except (RuntimeError,TypeError,ValueError,AttributeError) as e: report['warnings'].append(f'{kind}: {e}')
            if not selected and p['device']=='gpu': raise RuntimeError('GPU requested but no compatible Cycles compute device found')
            if not selected: report['warnings'].append('No Cycles GPU available; using CPU')
        cy.device=device; report['device']=selected or 'CPU'
        if cy.use_denoising and device == 'CPU':
            import _cycles
            if not getattr(_cycles, 'with_openimagedenoise', True):
                cy.use_denoising = False
                report['warnings'].append('This Blender build lacks OpenImageDenoise; rendered without CPU denoising')
        report['denoising'] = cy.use_denoising
    else:
        if p['device']=='cpu': raise ValueError('EEVEE requires graphics hardware; choose cycles for CPU rendering')
        ee=scene.eevee; ee.taa_render_samples=job['samples']; ee.use_raytracing=True
        for k,v in dict(use_shadows=True,shadow_ray_count=4,shadow_step_count=16,shadow_resolution_scale=1.,use_fast_gi=True,use_gtao=True,gi_diffuse_bounces=3,use_bokeh_jittered=quality=='final',use_overscan=True,overscan_size=5.).items(): optional(ee,k,v,report)
        optional(ee.ray_tracing_options,'resolution_scale','1' if quality=='final' else '2',report)
        report['device']='EEVEE graphics backend'
    # The 'standard' profile is the legacy flat-colour look; cinematic profiles refuse Standard.
    standard = p['profile'] == 'standard'
    look_color.apply_color_management(scene, view_transform=p['view_transform'] or ('Standard' if standard else 'AgX'),
                                      look='None', exposure=job['grade']['exposure'], allow_standard_2d=standard)

def apply_look(look,p):
    if legacy(p): return look
    # Retain scene identity and its light colours; don't overwrite the look with a generic genre.
    l=p['lighting']; look['sun']['energy']*=l['sun_multiplier']; look['sun']['angle']=min(180,look['sun']['angle']*l['softness']); look['ambient']['strength']*=l['ambient_multiplier']
    return look

def compositor(bpy,scene,p,job,look,report):
    """Subtle scene-linear grade before the view transform, installed by ``look_engine``."""
    grade = job['grade']
    # use the existing exposure as scene-specific compensation, not a second aggressive grade
    scene.view_settings.exposure = look.get('exposure', 0) + grade['exposure']
    warmth = grade['warmth']
    look_color.install_cdl_compositor(
        scene, saturation=grade['saturation'], contrast=grade['contrast'], gains=(1 + warmth, 1.0, 1 - warmth),
        bloom=grade['bloom'], vignette=grade['vignette'])
    report['compositor'] = {'space': 'scene_linear', 'vignette': grade['vignette']}

def lighting(bpy,scene,p,frames,report):
    """Camera-relative rig, custom animated lights, HDRI and atmosphere for one shot."""
    l = p['lighting']
    first = frames[0]['cam']
    target = list(first['target'])
    if l['rig'] != 'none':
        rig = look_lighting.camera_relative_rig(first['pos'], target, l['rig'], strength=l['strength'],
                                                softness=l['softness'])
        if rig['lights']:
            look_lighting.build_light_rig(scene, rig, prefix='cine_')
    for index, spec in enumerate(l['lights']):
        light = {'target': target, **spec}
        kind = light['type']
        track = look_lighting.sample_light_track(light, len(frames))
        made = look_lighting.new_light(
            scene, 'cine_' + light.get('name', str(index)), kind.upper(), light['position'],
            target=None if kind == 'point' else light['target'], power=light['power'],
            colour=track[0]['color'], size=light.get('size', 1))
        if light.get('keys'):
            look_lighting.animate_light(made, track)
    report['lighting'] = {'rig': l['rig'], 'custom_lights': len(l['lights']),
                          'animated_lights': sum(bool(x.get('keys')) for x in l['lights']),
                          'hdri': l['hdri'], 'volume_density': l['volume_density']}
    if l['hdri']:
        # lights the scene only; the set's own sky stays behind it
        look_lighting.apply_world_light(scene, {
            'schema': look_lighting.WORLD_SCHEMA, 'kind': 'hdri', 'path': str(asset_path(l['hdri'])),
            'strength': l['hdri_strength'], 'rotation_deg': l['hdri_rotation'], 'visible_to_camera': False})
    if l['volume_density']:
        _atmosphere(bpy, l['volume_bounds'], l['volume_density'])

def _atmosphere(bpy, bounds, density):
    bpy.ops.mesh.primitive_cube_add(size=1, location=bounds['center'])
    cube = bpy.context.object
    cube.name, cube.scale = 'cine_atmosphere', bounds['size']
    material = bpy.data.materials.new('cine_atmosphere')
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    volume = tree.nodes.new('ShaderNodeVolumePrincipled')
    volume.inputs['Density'].default_value = density
    volume.inputs['Anisotropy'].default_value = .25
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(volume.outputs['Volume'], output.inputs['Volume'])
    cube.data.materials.append(material)
