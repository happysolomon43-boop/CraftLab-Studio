"""Blender-only rendering integration. Required settings fail loudly; optional capabilities logged."""
import math, json
from pathlib import Path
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
    scene.view_settings.view_transform=p['view_transform'] or ('AgX' if p['profile']!='standard' else 'Standard')
    scene.view_settings.look='None'; scene.view_settings.exposure=job['grade']['exposure']; scene.view_settings.gamma=1.

def apply_look(look,p):
    if legacy(p): return look
    # Retain scene identity and its light colours; don't overwrite the look with a generic genre.
    l=p['lighting']; look['sun']['energy']*=l['sun_multiplier']; look['sun']['angle']=min(180,look['sun']['angle']*l['softness']); look['ambient']['strength']*=l['ambient_multiplier']
    return look

def compositor(bpy,scene,p,job,look,report):
    """Blender 4.x scene tree or Blender 5.x group. Linear-space subtle grading before AgX."""
    if hasattr(scene,'compositing_node_group'):
        tree=bpy.data.node_groups.new('cinematic_compositor','CompositorNodeTree'); tree.interface.new_socket(name='Image',in_out='OUTPUT',socket_type='NodeSocketColor'); scene.compositing_node_group=tree; output_type='NodeGroupOutput'
    else:
        scene.use_nodes=True; tree=scene.node_tree; tree.nodes.clear(); output_type='CompositorNodeComposite'
    n=tree.nodes; link=tree.links.new; grade=job['grade']; rl=n.new('CompositorNodeRLayers'); cur=rl.outputs['Image']
    def node(kind): return n.new(kind)
    # use the existing exposure as scene-specific compensation, not a second aggressive grade
    scene.view_settings.exposure=look.get('exposure',0)+grade['exposure']
    if grade['bloom']>0:
        g=node('CompositorNodeGlare')
        if g.inputs.get('Type') is not None:
            g.inputs['Type'].default_value='Bloom'; g.inputs['Threshold'].default_value=1.2; g.inputs['Strength'].default_value=grade['bloom']; g.inputs['Size'].default_value=.35
        else:
            g.glare_type='FOG_GLOW'; g.threshold=1.2; g.size=7; g.mix=-1+grade['bloom']
        link(cur,g.inputs['Image']); cur=g.outputs['Image']
    hs=node('CompositorNodeHueSat'); hs.inputs['Saturation'].default_value=grade['saturation']; link(cur,hs.inputs['Image']); cur=hs.outputs['Image']
    if grade['contrast']:
        bc=node('CompositorNodeBrightContrast'); bc.inputs['Contrast'].default_value=grade['contrast']*100; link(cur,bc.inputs['Image']); cur=bc.outputs['Image']
    if grade['warmth']:
        # multiply RGB by channel gains; preserve alpha and avoid global hue rotation
        gains = (1+grade['warmth'], 1., 1-grade['warmth'], 1.)
        if output_type == 'CompositorNodeComposite':
            mix = node('CompositorNodeMixRGB')
            mix.blend_type = 'MULTIPLY'
            mix.inputs[0].default_value = 1.
            mix.inputs[2].default_value = gains
            link(cur, mix.inputs[1])
            cur = mix.outputs[0]
        else:
            mix = node('ShaderNodeMix')
            mix.data_type = 'RGBA'
            mix.blend_type = 'MULTIPLY'
            mix.inputs[0].default_value = 1.
            mix.inputs[7].default_value = gains
            link(cur, mix.inputs[6])
            cur = mix.outputs[2]
    if grade['vignette']:
        # vignette is a deterministic display-space post pass shared by both orchestration paths.
        report['vignette']=grade['vignette']
    output=node(output_type); link(cur,output.inputs[0]); scene.render.use_compositing=True

def lighting(bpy,scene,p,frames,report):
    from mathutils import Vector
    from .config import asset_path
    from .light_track import samples, linear_rgb
    l=p['lighting']; first=frames[0]['cam']; target=Vector(first['target']); front=Vector(first['pos'])-target; front.z=0
    if front.length<.001: front=Vector((0,-1,0))
    front.normalize(); right=Vector((-front.y,front.x,0)); up=Vector((0,0,1))
    def add(name,kind,pos,tgt,power,col,size):
        data=bpy.data.lights.new('cine_'+name,kind.upper()); data.energy=power; data.color=linear_rgb(col)
        ob=bpy.data.objects.new(data.name,data); scene.collection.objects.link(ob); ob.location=pos
        if kind=='area': data.shape='DISK'; data.size=size
        elif kind in ('point','spot'): data.shadow_soft_size=size
        if kind!='point':
            direction=Vector(tgt)-Vector(pos)
            if direction.length<1e-5: raise ValueError('Light target coincides with light')
            ob.rotation_euler=direction.to_track_quat('-Z','Y').to_euler()
        return ob
    rigs={'portrait':(950,320,650),'soft':(650,440,350),'dramatic':(850,100,850),'rim':(0,0,700)}
    if l['rig']!='none':
        for (name,vec,col,size),power in zip([('key',front*7-right*5+up*6,'#fff0df',6),('fill',front*5+right*6+up*3,'#dce9ff',7),('rim',-front*6+right*2+up*6,'#fff4d9',4)],rigs[l['rig']]):
            if power: add(name,'area',target+vec,target,power*l['strength'],col,size*l['softness'])
    for i,x in enumerate(l['lights']):
        track=samples(x,len(frames)); ob=add(x.get('name',str(i)),x['type'],x['position'],x.get('target',target),x['power'],x.get('color','#ffffff'),x.get('size',1)); data=ob.data
        if x.get('keys'):
            ob.rotation_mode='QUATERNION'; previous=None
            for f,state in enumerate(track,1):
                ob.location=state['position']; ob.keyframe_insert('location',frame=f); data.energy=state['power']; data.keyframe_insert('energy',frame=f); data.color=state['color']; data.keyframe_insert('color',frame=f)
                channel='size' if x['type']=='area' else 'shadow_soft_size'; setattr(data,channel,state['size']); data.keyframe_insert(channel,frame=f)
                if x['type']!='point':
                    q=(Vector(state['target'])-ob.location).to_track_quat('-Z','Y')
                    if previous is not None and q.dot(previous)<0: q.negate()
                    previous=q.copy();ob.rotation_quaternion=q;ob.keyframe_insert('rotation_quaternion',frame=f)
            ad=data.animation_data
            try: curves=ad.action.fcurves
            except AttributeError: curves=[fc for layer in ad.action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
            for fc in curves:
                for kp in fc.keyframe_points:kp.interpolation='LINEAR'
    report['lighting']={'rig':l['rig'],'custom_lights':len(l['lights']),'animated_lights':sum(bool(x.get('keys')) for x in l['lights']),'hdri':l['hdri'],'volume_density':l['volume_density']}
    if l['hdri']:
        tree=scene.world.node_tree; n=tree.nodes; link=tree.links.new; out=next(x for x in n if x.type=='OUTPUT_WORLD'); old=out.inputs['Surface'].links[0].from_socket
        tex=n.new('ShaderNodeTexEnvironment'); tex.image=bpy.data.images.load(str(asset_path(l['hdri'])),check_existing=True); coords=n.new('ShaderNodeTexCoord'); mapping=n.new('ShaderNodeMapping'); mapping.inputs['Rotation'].default_value[2]=math.radians(l['hdri_rotation']); link(coords.outputs['Normal'],mapping.inputs['Vector']); link(mapping.outputs['Vector'],tex.inputs['Vector']); bg=n.new('ShaderNodeBackground'); bg.inputs['Strength'].default_value=l['hdri_strength']; link(tex.outputs['Color'],bg.inputs['Color']); path=n.new('ShaderNodeLightPath'); mix=n.new('ShaderNodeMixShader'); link(path.outputs['Is Camera Ray'],mix.inputs[0]); link(bg.outputs[0],mix.inputs[1]); link(old,mix.inputs[2]); link(mix.outputs[0],out.inputs['Surface'])
    if l['volume_density']:
        bounds=l['volume_bounds']; bpy.ops.mesh.primitive_cube_add(size=1,location=bounds['center']); ob=bpy.context.object; ob.name='cine_atmosphere'; ob.scale=bounds['size']; mat=bpy.data.materials.new('cine_atmosphere'); mat.use_nodes=True; tree=mat.node_tree; tree.nodes.clear(); v=tree.nodes.new('ShaderNodeVolumePrincipled'); v.inputs['Density'].default_value=l['volume_density']; v.inputs['Anisotropy'].default_value=.25; out=tree.nodes.new('ShaderNodeOutputMaterial'); tree.links.new(v.outputs['Volume'],out.inputs['Volume']); ob.data.materials.append(mat)
