"""Live P08 gate: render and measure inside Blender.

    blender --background --python tests/worlds_look/blender_p08_audit.py -- --out /tmp/p08_audit [--only color,lights,face,groom]

Also runs as ``python tests/worlds_look/blender_p08_audit.py -- --out ...`` with the ``bpy`` module.

Prints one PASS/FAIL line per check, writes ``p08_audit.json`` and exits non-zero on any failure.
"""
import json
import math
import sys
import traceback
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from look_engine import color as C  # noqa: E402
from look_engine import lighting as L  # noqa: E402
from look_engine import materials as M  # noqa: E402
from look_engine import styles as S  # noqa: E402

RESULTS = []


def check(section, name, passed, detail=''):
    RESULTS.append({'section': section, 'name': name, 'passed': bool(passed), 'detail': str(detail)[:400]})
    print(f"[{'PASS' if passed else 'FAIL'}] {section}: {name}  {detail}"[:300])


def raises(kind, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except kind:
        return True
    return False


def fresh(width=240, height=160, samples=12):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.samples, scene.cycles.use_denoising, scene.cycles.seed = samples, False, 7
    scene.render.resolution_x, scene.render.resolution_y = width, height
    return scene


def camera(scene, location, target, *, ortho=None):
    data = bpy.data.cameras.new('cam')
    ob = bpy.data.objects.new('cam', data)
    scene.collection.objects.link(ob)
    ob.location = location
    L.aim(ob, target)
    if ortho:
        data.type, data.ortho_scale = 'ORTHO', ortho
    scene.camera = ob
    return ob


def plane(name, corners, material=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(corners, [], [list(range(len(corners)))])
    mesh.update()
    ob = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(ob)
    if material:
        mesh.materials.append(material)
    return ob


def emissive(name, linear_rgb):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    emission = tree.nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value = (*linear_rgb, 1)
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    tree.links.new(emission.outputs[0], output.inputs['Surface'])
    return material


def render(scene, path):
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    return path


def pixels(path):
    import numpy as np

    image = bpy.data.images.load(str(path), check_existing=False)
    width, height = image.size
    data = np.empty(width * height * 4, np.float32)
    image.pixels.foreach_get(data)
    bpy.data.images.remove(image)
    return data.reshape(height, width, 4)[::-1]


# ---- colour ---------------------------------------------------------------------------
CHART = {'black': (0.0, 0.0, 0.0), 'grey18': (0.18, 0.18, 0.18), 'white': (0.9, 0.9, 0.9),
         'red': (0.4, 0.02, 0.02), 'green': (0.02, 0.35, 0.02), 'blue': (0.02, 0.03, 0.45)}


def chart_scene():
    scene = fresh(240, 40, 4)
    camera(scene, (3, -5, 0), (3, 0, 0), ortho=6)
    for i, (name, value) in enumerate(CHART.items()):
        plane(name, [(i, 0, -0.5), (i + 1, 0, -0.5), (i + 1, 0, 0.5), (i, 0, 0.5)], emissive(name, value))
    return scene


def color_checks(out):
    import numpy as np

    scene = chart_scene()
    check('color', 'Standard view transform is refused by default',
          raises(ValueError, C.apply_color_management, scene, view_transform='Standard', look='None'))
    view = C.apply_color_management(scene, look='None')
    check('color', 'AgX is applied', view['view_transform'] == 'AgX', view)
    render(scene, out / 'chart.png')
    data = pixels(out / 'chart.png')
    roi = {name: [i * 40 + 10, 10, i * 40 + 30, 30] for i, name in enumerate(CHART)}
    patches = {n: [round(float(v), 4) for v in np.median(data[y0:y1, x0:x1, :3].reshape(-1, 3), axis=0)]
               for n, (x0, y0, x1, y1) in roi.items()}
    grey = C.luminance(patches['grey18'])
    check('color', '0.18 grey lands at 0.42..0.47 display under AgX', 0.42 <= grey <= 0.47, round(grey, 4))
    check('color', 'chart neutrals stay neutral and ordered',
          patches['black'][0] < grey < patches['white'][0]
          and max(patches['grey18']) - min(patches['grey18']) < 0.02, patches)
    check('color', 'the default AgX look exists on this build',
          C.apply_color_management(scene)['look'] == C.DEFAULT_LOOK)

    C.apply_color_management(scene, look='None')
    with C.data_encoding(scene, colour=False):
        inside = scene.view_settings.view_transform
    check('color', 'data encoding is temporary', inside == 'Raw' and scene.view_settings.view_transform == 'AgX')

    def mean(path, name):
        x0, y0, x1, y1 = roi[name]
        return pixels(path)[y0:y1, x0:x1, :3].reshape(-1, 3).mean(axis=0)

    C.install_cdl_compositor(scene, {'slope': [1.6, 1.0, 0.6]})
    render(scene, out / 'chart_cdl.png')
    before, after = mean(out / 'chart.png', 'grey18'), mean(out / 'chart_cdl.png', 'grey18')
    check('color', 'ASC CDL slope warms the grade before the view transform',
          after[0] > before[0] + 0.03 and after[2] < before[2] - 0.03 and abs(after[1] - before[1]) < 0.03,
          (before.round(3).tolist(), after.round(3).tolist()))

    scene = fresh(200, 120, 4)
    camera(scene, (0, -5, 0), (0, 0, 0), ortho=4)
    plane('field', [(-3, 0, -2), (3, 0, -2), (3, 0, 2), (-3, 0, 2)], emissive('field', (0.18, 0.18, 0.18)))
    C.apply_color_management(scene, look='None')
    C.install_cdl_compositor(scene, None, vignette=0.4)
    data = pixels(render(scene, out / 'vignette.png'))
    centre, corner = float(data[55:65, 95:105, :3].mean()), float(data[:8, :8, :3].mean())
    check('color', 'scene-linear vignette keeps the centre and darkens corners',
          abs(centre - grey) < 0.02 and corner < centre - 0.06 and data.shape[:2] == (120, 200),
          (round(centre, 3), round(corner, 3)))

    def image(name, space):
        picture = bpy.data.images.new(name, 4, 4)
        picture.colorspace_settings.name = space
        return picture

    material = bpy.data.materials.new('audit')
    material.use_nodes = True
    tree = material.node_tree
    shader = tree.nodes.get('Principled BSDF')
    for socket, space in (('Roughness', 'sRGB'), ('Base Color', 'Non-Color')):
        node = tree.nodes.new('ShaderNodeTexImage')
        node.image = image(socket, space)
        tree.links.new(node.outputs['Color'], shader.inputs[socket])
    issues = sorted(f['issue'] for f in C.audit_textures_colorspace([material]))
    check('color', 'audit catches both colour-space mistakes',
          issues == ['colour_map_read_as_data', 'data_map_decoded_as_colour'], issues)

    cutout = bpy.data.images.new('cutout', 16, 16, alpha=True)
    data = np.zeros((16, 16, 4), np.float32)
    data[4:12, 4:12] = (0.6, 0.6, 0.6, 1.0)
    cutout.pixels.foreach_set(data.ravel())
    cutout.alpha_mode = 'STRAIGHT'
    halo = [f['issue'] for f in C.audit_alpha_premult([cutout])]
    data[..., :3] = 0.6
    cutout.pixels.foreach_set(data.ravel())
    check('color', 'audit catches a dark halo and passes bled edges',
          halo == ['dark_edge_halo'] and C.audit_alpha_premult([cutout]) == [], halo)


# ---- light ------------------------------------------------------------------------------
def sphere(name, location, radius, roughness=0.6, colour=(0.5, 0.5, 0.5)):
    import bmesh

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=4, radius=radius)
    for face in bm.faces:
        face.smooth = True
    bm.to_mesh(mesh)
    bm.free()
    ob = bpy.data.objects.new(name, mesh)
    ob.location = location
    bpy.context.scene.collection.objects.link(ob)
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*colour, 1)
    shader.inputs['Roughness'].default_value = roughness
    mesh.materials.append(material)
    return ob


def light_checks(out):
    scene = fresh(160, 160, 16)
    key, fill, rim = L.apply_turntable_rig(scene, (0, 0, 0), 0.5)
    check('lights', 'turntable key is three times the fill', abs(key.data.energy / fill.data.energy - 3) < 1e-4)
    azimuths = [round(L.azimuth_of(light.location)) for light in (key, fill, rim)]
    check('lights', 'turntable azimuths are -45, 60, 145', azimuths == [-45, 60, 145], azimuths)

    scene = fresh()
    rig = {'schema': L.RIG_SCHEMA, 'lights': [
        {'id': 'k', 'kind': 'SPOT', 'position_m': [0, -2, 2], 'target_m': [0, 0, 0], 'power': 10, 'spot_deg': 40,
         'kelvin': 3200, 'keys': [{'frame': 6, 'power': 80, 'position_m': [2, -2, 2]}]},
        {'id': 's', 'kind': 'SUN', 'position_m': [0, 0, 5], 'target_m': [1, 1, 0], 'power': 2, 'size_m': 0.01}]}
    spot, sun = L.build_light_rig(scene, rig, frames=8)
    kinds = [spot.data.type, sun.data.type]
    check('lights', 'light-rig builds each kind with Kelvin colour',
          kinds == ['SPOT', 'SUN'] and spot.data.color[0] > spot.data.color[2], kinds)
    modes = {point.interpolation for owner in (spot, spot.data) for curve in L.animation_curves(owner)
             for point in curve.keyframe_points}
    counts = (len(L.animation_curves(spot)), len(L.animation_curves(spot.data)))
    check('lights', 'animated lights are linear on object AND data curves',
          modes == {'LINEAR'} and min(counts) > 0, (modes, counts))
    scene.frame_set(7)
    check('lights', 'the keyed end state is reached', abs(spot.data.energy - 80) < 1e-3
          and abs(spot.location.x - 2) < 1e-4, (spot.data.energy, tuple(spot.location)))
    check('lights', 'a missing IES profile is an error', raises(
        FileNotFoundError, L.new_light, scene, 'x', 'POINT', (0, 0, 1), power=1, ies_path=out / 'none.ies'))

    missing = {'schema': L.WORLD_SCHEMA, 'kind': 'hdri', 'path': str(out / 'absent.exr')}
    check('lights', 'a missing HDRI fails closed', raises(FileNotFoundError, L.apply_world_light, fresh(), missing))

    # An HDRI that is bright only overhead: with view-direction lookup the floor of the frame stays dark.
    scene = fresh(80, 80, 4)
    panorama = bpy.data.images.new('pano', 64, 32, alpha=False, float_buffer=True)
    import numpy as np
    sky = np.zeros((32, 64, 4), np.float32)
    sky[..., 3] = 1
    sky[20:, :, :3] = 2.0                                        # rows run bottom-up: this is the zenith side
    panorama.pixels.foreach_set(sky.ravel())
    panorama.filepath_raw, panorama.file_format = str(out / 'sky.exr'), 'OPEN_EXR'
    panorama.save()
    L.apply_world_light(scene, {'schema': L.WORLD_SCHEMA, 'kind': 'hdri', 'path': str(out / 'sky.exr')})
    nodes = scene.world.node_tree.nodes
    mapping = next(n for n in nodes if n.type == 'MAPPING')
    source = mapping.inputs['Vector'].links[0].from_socket.name
    check('lights', 'HDRI is looked up by TexCoord.Generated', source == 'Generated', source)
    cam = camera(scene, (0, 0, 0), (0, 1, 0))
    cam.data.lens = 18
    C.apply_color_management(scene, look='None')
    data = pixels(render(scene, out / 'hdri.png'))
    top, bottom = float(data[:8, :, :3].mean()), float(data[-8:, :, :3].mean())
    check('lights', 'the overhead light is rendered overhead', top > 0.5 and bottom < 0.1,
          (round(top, 3), round(bottom, 3)))

    for kind, extra in (('gradient_sky', {'horizon': '#ff8040', 'zenith': '#2040ff'}), ('solid', {'color': 5000}),
                        ('multiple_scattering', {'sun_elevation_deg': 20})):
        scene = fresh()
        L.apply_world_light(scene, {'schema': L.WORLD_SCHEMA, 'kind': kind, **extra})
        check('lights', f'{kind} world builds', scene.world is not None)

    scene = fresh()
    hero = sphere('hero', (0, 0, 0), 0.5)
    camera(scene, (0, -3, 0.3), (0, 0, 0))
    backdrop = sphere('clutter', (0, 2, 0), 1.0)
    report = L.verify_relight_integrity(scene, hero, out / 'relight')
    check('lights', 'opposite warm/cool keys flip sides and chromaticity', report['passed'], report['sides'])
    check('lights', 'the scene is restored after relighting',
          not backdrop.hide_render and not any(o.name.startswith('_relight') for o in scene.objects))


def uv_mesh(name, build, material):
    """A primitive with a ``UVMap``, smooth shaded, holding ``material``."""
    build()
    ob = bpy.context.object
    ob.name = name
    ob.data.uv_layers[0].name = 'UVMap'
    ob.data.materials.append(material)
    for polygon in ob.data.polygons:
        polygon.use_smooth = len(ob.data.polygons) > 50
    return ob


def hair_patch(material, centre, strands=900, points=6):
    import random

    rng = random.Random(3)
    curves = bpy.data.hair_curves.new('patch')
    curves.add_curves([points] * strands)
    positions, radii = [], []
    for _ in range(strands):
        x, y = rng.uniform(-.12, .12), rng.uniform(-.02, .02)
        sway = rng.uniform(-.015, .015)
        for i in range(points):
            t = i / (points - 1)
            positions.extend((centre[0] + x + sway * t * t, centre[1] + y - .05 * t * t, centre[2] + .13 - .26 * t))
            radii.append(.0009 * (1 - .8 * t))
    curves.position_data.foreach_set('vector', positions)
    curves.attributes.new('radius', 'FLOAT', 'POINT').data.foreach_set('value', radii)
    curves.materials.append(material)
    ob = bpy.data.objects.new('patch', curves)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def material_checks(out):
    scene = fresh(960, 640, 48)
    scene.cycles.use_denoising = False
    presets = (('cotton', '#c8553d'), ('denim_twill', '#33507a'), ('silk', '#7b2a52'), ('knitted_wool', '#c9b98f'),
               ('leather', '#5a3420'))
    swatch = lambda: bpy.ops.mesh.primitive_uv_sphere_add(segments=96, ring_count=64, radius=.14)
    made = {}
    for index, (preset, colour) in enumerate(presets):
        made[preset] = M.build_textile_shader(bpy, preset, preset, colour)
        ob = uv_mesh(preset, swatch, made[preset])
        ob.location = ((index - 2) * .34, 0, .18)
        ob.rotation_euler = (math.radians(70), 0, math.radians(20))
    made['skin'] = M.build_skin_shader(bpy, 'skin', '#c98d6f')
    uv_mesh('skin', swatch, made['skin']).location = (-.68, 0, -.18)
    made['layered'] = M.build_layered_surface(bpy, 'layered', '#2f6d62', wear=.9, grime=.8)
    box = uv_mesh('layered', lambda: bpy.ops.mesh.primitive_cube_add(size=.22), made['layered'])
    bevel = box.modifiers.new('bevel', 'BEVEL')
    bevel.width, bevel.segments = .012, 3
    subdivide = box.modifiers.new('cuts', 'SUBSURF')
    subdivide.subdivision_type, subdivide.levels, subdivide.render_levels = 'SIMPLE', 3, 3
    box.location, box.rotation_euler = (-.34, 0, -.18), (math.radians(20), 0, math.radians(35))
    made['metal'] = M.build_principled(bpy, 'metal', '#d8b46a', roughness=.25, metallic=1.0)
    uv_mesh('metal', swatch, made['metal']).location = (0, 0, -.18)
    made['glass'] = M.build_principled(bpy, 'glass', '#dff2ff', roughness=.03, transmission=1.0)
    uv_mesh('glass', swatch, made['glass']).location = (.34, 0, -.18)
    made['hair'] = M.build_hair_shader(bpy, 'hair', melanin=.5, roughness=.3)
    hair_patch(made['hair'], (.68, 0, -.18))
    camera(scene, (0, -3, 0), (0, 0, 0), ortho=1.75)
    L.apply_turntable_rig(scene, (0, 0, 0), .5, azimuth_deg=-40, key_power=120)
    L.apply_world_light(scene, {'schema': L.WORLD_SCHEMA, 'kind': 'solid', 'color': '#404248'})
    C.apply_color_management(scene, look='None')
    data = pixels(render(scene, out / 'swatches.png'))
    lit = float((data[:, :, :3].max(-1) > .08).mean())
    check('materials', 'swatch sheet renders every shader', lit > .25, round(lit, 3))
    check('materials', 'no texture node failed to compile (no magenta)',
          float(((data[:, :, 0] > .95) & (data[:, :, 1] < .05) & (data[:, :, 2] > .95)).mean()) < .001)
    outputs = sorted(n.target for n in made['hair'].node_tree.nodes if n.type == 'OUTPUT_MATERIAL')
    check('materials', 'hair has a Cycles BSDF and an EEVEE fallback output', outputs == ['CYCLES', 'EEVEE'], outputs)
    check('materials', 'textiles read UVs, never screen or world position',
          all(not any(n.type in ('TEX_COORD', 'NEW_GEOMETRY', 'CAMERA') for n in made[p].node_tree.nodes)
              for p, _ in presets))
    made['cotton']['studio_fabricated_artwork'] = True
    check('materials', 'a protected material cannot be rebuilt',
          raises(ValueError, M.build_textile_shader, bpy, 'cotton', 'silk', '#000000', material=made['cotton']))
    check('materials', 'five textile presets are physically distinct',
          len({json.dumps(M.TEXTILES[p], sort_keys=True) for p, _ in presets}) == 5)


# ---- styles ------------------------------------------------------------------------------------
def _uv_sphere(name, material, *, radius=1.0, segments=64):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=segments // 2, radius=radius)
    ob = bpy.context.object
    ob.name = name
    bpy.ops.object.shade_smooth()
    ob.data.materials.clear()
    ob.data.materials.append(material)
    return ob


def _sun(scene, direction, power=3.14159):
    data = bpy.data.lights.new('sun', 'SUN')
    data.energy, data.angle = power, 0.0
    ob = bpy.data.objects.new('sun', data)
    scene.collection.objects.link(ob)
    ob.location = [v * 5 for v in direction]
    L.aim(ob, (0, 0, 0))
    return ob


def _band_share(image, mask, levels=4):
    """How much of the masked area falls into its ``levels`` commonest flat tones."""
    import numpy as np

    tones = np.round(image[mask][:, :3] * 40).astype(int)
    _, counts = np.unique(tones, axis=0, return_counts=True)
    return float(np.sort(counts)[::-1][:levels].sum() / counts.sum())


def _disc(size, fraction):
    import numpy as np

    y, x = np.mgrid[0:size, 0:size]
    return (x - size / 2 + 0.5) ** 2 + (y - size / 2 + 0.5) ** 2 < (size / 2 * fraction) ** 2


def _cel_checks(out):
    key = (0.55, -0.7, 0.45)
    for engine in ('CYCLES', 'BLENDER_EEVEE'):
        scene = fresh(160, 160, 16)
        scene.render.engine = engine
        C.apply_color_management(scene, view_transform='Standard', look=None, allow_standard_2d=True)
        material = S.build_cel_shader(bpy, 'cel', '#c8553d', key_direction=key)
        _uv_sphere('ball', material)
        _sun(scene, key)
        camera(scene, (0, -5, 0), (0, 0, 0), ortho=2.4)
        image = pixels(render(scene, out / f'cel_{engine.lower()}.png'))
        share = _band_share(image, _disc(160, 0.75), levels=3)
        check('styles', f'{engine} cel renders in three flat bands', share > 0.9, f'share={share:.3f}')
        S.validate_temporal_stability(material)
    check('styles', 'cel graph passes the deforming-actor validator', True)
    hatched = S.build_cel_shader(bpy, 'hatched', '#c8553d', coordinates='rest', grain=0.3,
                                 hatching={'scale': 8.0, 'strength': 0.5})
    check('styles', 'rest_position hatching and grain pass the validator', not S.temporal_findings(hatched),
          S.temporal_findings(hatched))
    for socket in ('Window', 'Camera', 'Object'):
        bad = S.build_cel_shader(bpy, f'bad_{socket}', '#888888', hatching={'scale': 8.0})
        coords = bad.node_tree.nodes.new('ShaderNodeTexCoord')
        mapping = next(n for n in bad.node_tree.nodes if n.bl_idname == 'ShaderNodeMapping')
        bad.node_tree.links.new(coords.outputs[socket], mapping.inputs['Vector'])
        check('styles', f'negative: {socket} coordinates are rejected',
              raises(ValueError, S.validate_temporal_stability, bad))


def _added_width(before, after):
    """Pixels the hull adds to each side of the silhouette, counting anti-aliased coverage."""
    rows = range(before.shape[0] // 2 - 8, before.shape[0] // 2 + 8)
    return float(sum(after[r, :, 3].sum() - before[r, :, 3].sum() for r in rows) / (2 * len(rows)))


def _rigged_contour_check(out):
    """A skinned actor walks away by its bone while the object origin stays put."""
    widths, areas, reach = {}, {}, {}
    for label, depth in (('near', 0.0), ('far', 4.0)):
        scene = fresh(320, 320, 16)
        scene.render.film_transparent = True
        C.apply_color_management(scene, view_transform='Standard', look=None, allow_standard_2d=True)
        ball = _uv_sphere('ball', emissive('flat', (0.6, 0.5, 0.4)), segments=96)
        rig_data = bpy.data.armatures.new('rig')
        rig = bpy.data.objects.new('rig', rig_data)
        scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode='EDIT')
        bone = rig_data.edit_bones.new('DEF_hips')
        bone.head, bone.tail = (0, 0, 0), (0, 0, 0.3)
        bpy.ops.object.mode_set(mode='OBJECT')
        ball.vertex_groups.new(name='DEF_hips').add(range(len(ball.data.vertices)), 1.0, 'REPLACE')
        ball.modifiers.new('skin', 'ARMATURE').object = rig
        rig.pose.bones['DEF_hips'].location = (0, 0, -depth)      # bone -Z is world +Y: away from the camera
        cam = camera(scene, (0, -4, 0), (0, 0, 0))
        cam.data.lens = 50 * (4 + depth) / 4                       # same framing at both depths
        bpy.context.view_layer.update()
        before = pixels(render(scene, out / f'rigged_{label}_off.png'))
        record = S.add_inverted_hull(bpy, ball, cam, resolution=(320, 320), width_px=2.5)
        bpy.context.view_layer.update()
        widths[label] = round(_added_width(before, pixels(render(scene, out / f'rigged_{label}.png'))), 3)
        areas[label] = float(before[:, :, 3].sum())
        solid = ball.evaluated_get(bpy.context.evaluated_depsgraph_get()).modifiers['studio_hull']
        reach[label] = round(solid.thickness / record['thickness_per_metre'], 4)
    check('styles', 'the hull driver reads the bone distance, not the still object origin',
          reach == {'near': 4.0, 'far': 8.0} and abs(areas['far'] / areas['near'] - 1) < 0.08, (reach, areas))
    check('styles', 'a skinned actor keeps its line width when its bones carry it away',
          record['anchor'] == ['rig', 'DEF_hips'] and all(abs(w - 2.5) <= 0.4 for w in widths.values()),
          (widths, record['anchor']))


def _contour_checks(out):
    import numpy as np

    widths = {}
    for label, distance in (('near', 4.0), ('far', 8.0)):
        scene = fresh(320, 320, 16)
        scene.render.film_transparent = True
        C.apply_color_management(scene, view_transform='Standard', look=None, allow_standard_2d=True)
        material = emissive('flat', (0.6, 0.5, 0.4))
        ball = _uv_sphere('ball', material, segments=96)
        cam = camera(scene, (0, -distance, 0), (0, 0, 0))
        cam.data.lens = 50 * distance / 4.0          # same framing, so only the line width could change
        before = pixels(render(scene, out / f'hull_{label}_off.png'))
        record = S.add_inverted_hull(bpy, ball, cam, resolution=(320, 320), width_px=2.5)
        bpy.context.view_layer.update()
        after = pixels(render(scene, out / f'hull_{label}.png'))
        widths[label] = round(_added_width(before, after), 3)
        inner = _disc(320, 0.4)
        drift = float(np.abs(after[inner][:, :3] - before[inner][:, :3]).max())
        check('styles', f'{label} hull leaves the model face untouched', drift < 0.02, f'max={drift:.4f}')
        thickness = ball.evaluated_get(bpy.context.evaluated_depsgraph_get()).modifiers['studio_hull'].thickness
        check('styles', f'{label} hull thickness follows camera distance',
              abs(thickness - distance * record['thickness_per_metre']) < 1e-6, f'{thickness:.5f} m')
    check('styles', 'a 2.5 px contour adds 2.5 px at both camera distances',
          all(abs(w - 2.5) <= 0.4 for w in widths.values()), widths)
    _rigged_contour_check(out)

    scene = fresh(200, 200, 8)
    scene.render.engine = 'BLENDER_EEVEE'
    C.apply_color_management(scene, view_transform='Standard', look=None, allow_standard_2d=True)
    bpy.ops.mesh.primitive_cube_add(size=1.6)
    cube = bpy.context.object
    cube.data.materials.append(emissive('paper', (0.8, 0.8, 0.8)))
    camera(scene, (3.2, -4.0, 2.6), (0, 0, 0))
    S.add_line_art(bpy, scene, cube, radius_m=0.012)
    image = pixels(render(scene, out / 'lineart_eevee.png'))
    dark = int(((image[..., :3].sum(axis=2) < 0.25) & (image[..., 3] > 0.5)
                & _disc(200, 0.95)).sum())
    lit = int((image[..., :3].sum(axis=2) > 1.5).sum())
    check('styles', 'Line Art draws contour and crease strokes over the cube', dark > 250 and lit > 2000,
          f'dark={dark} lit={lit}')
    check('styles', 'negative: soft crease thresholds are refused',
          raises(ValueError, S.add_line_art, bpy, scene, cube, crease_deg=60))


def _orbit_scene(scene, material, frames=24, size=192):
    """A bending, stretched actor seen by an orbiting camera."""
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.cycles.samples = 24
    actor = _uv_sphere('actor', material, radius=0.8, segments=96)
    actor.scale = (0.8, 0.8, 1.35)
    bend = actor.modifiers.new('bend', 'SIMPLE_DEFORM')
    bend.deform_method, bend.deform_axis = 'BEND', 'Y'
    S.ensure_rest_position(actor)
    cam = camera(scene, (0, -5, 0), (0, 0, 0))
    scene.frame_start, scene.frame_end = 1, frames
    for frame in range(1, frames + 1):
        phase = (frame - 1) / (frames - 1)
        bend.angle = math.radians(30) * math.sin(phase * math.pi)
        bend.keyframe_insert('angle', frame=frame)
        swing = math.radians(-12 + 24 * phase)
        cam.location = (5 * math.sin(swing), -5 * math.cos(swing), 0.3)
        L.aim(cam, (0, 0, 0))
        cam.keyframe_insert('location', frame=frame)
        cam.keyframe_insert('rotation_euler', frame=frame)
    return scene, actor


def _stability_checks(out):
    frames = list(range(1, 25))
    hatching = {'scale': 2.2, 'strength': 0.6, 'below': 2.0}
    results = {}
    for label in ('uv', 'window'):
        scene = fresh()
        material = S.build_cel_shader(bpy, 'cel', '#d08060', hatching=hatching, self_light=1.0,
                                      key_direction=(0.5, -0.7, 0.5))
        if label == 'window':                           # the mistake the invariant exists to stop
            tree = material.node_tree
            coords = tree.nodes.new('ShaderNodeTexCoord')
            for mapping in [n for n in tree.nodes if n.bl_idname == 'ShaderNodeMapping']:
                tree.links.new(coords.outputs['Window'], mapping.inputs['Vector'])
                mapping.inputs['Scale'].default_value = (6.0, 6.0, 1.0)
        scene, actor = _orbit_scene(scene, material)
        beauty, vectors, masks = S.capture_stability_frames(bpy, scene, [actor], out / f'seq_{label}', frames=frames)
        results[label] = S.verify_temporal_stability(beauty, vectors, masks)
        _save_strip(beauty, out / f'stability_{label}.png')
    good, bad = results['uv'], results['window']
    check('styles', '24-frame orbit with a deforming actor stays stable on UV hatching', good.passed,
          f'rms={good.luminance_rms} jitter={good.edge_jitter_px}px overlap={good.min_overlap_pixels}')
    check('styles', 'negative: screen-space hatching fails the same measurement',
          not bad.passed and bad.luminance_rms > 2 * good.luminance_rms, f'rms={bad.luminance_rms}')


def _save_strip(frames, path):
    import numpy as np

    row = np.concatenate([frames[i] for i in (0, 6, 12, 18, 23)], axis=1)
    srgb = np.clip(C.linear_to_srgb(np.clip(row, 0, 1)), 0, 1)
    try:
        from PIL import Image
        Image.fromarray(np.round(srgb * 255).astype(np.uint8)).save(path)
    except ModuleNotFoundError:
        h, w = srgb.shape[:2]
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., :3] = srgb[::-1].astype(np.float32)
        img = bpy.data.images.new('_p08_strip_tmp', w, h, alpha=False)
        img.colorspace_settings.name = 'Non-Color'
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = str(path)
        img.file_format = 'PNG'
        img.save()
        bpy.data.images.remove(img)


def style_checks(out):
    _cel_checks(out)
    _contour_checks(out)
    _stability_checks(out)


# ---- faces and grooming ---------------------------------------------------------------
def _face_scene(samples=24, size=384):
    from visual_asset_engine.modeling import character_craft as CC

    scene = fresh(size, size, samples)
    scene.cycles.use_denoising = True
    C.apply_color_management(scene)
    face = CC.build_face()
    L.apply_turntable_rig(scene, (0, -0.04, 0), 0.14, azimuth_deg=-30.0, key_power=45.0)
    cam = camera(scene, (0, -1.0, 0), (0, -0.04, 0), ortho=0.26)
    return CC, scene, face, cam


def face_checks(out):
    CC, scene, face, cam = _face_scene()
    report = CC.verify_face_anatomy(face.skin, face.eye_objects(), face.oral_objects(), face.rig)
    check('face', 'anatomy passes every pose', report.passed,
          report.failures[:3] or f'{len(report.checks)} checks')
    moved = CC.verify_facs_controls(face)
    check('face', 'every FACS control moves the face', len(moved) >= 26, f'{len(moved)} controls')
    for ob in face.eyes['L'].objects():
        ob.location.y += 0.012
    bpy.context.view_layer.update()
    buried = CC.verify_face_anatomy(face.skin, face.eye_objects(), face.oral_objects(), face.rig)
    check('face', 'negative: a buried eye fails', not buried.passed, len(buried.failures))
    for ob in face.eyes['L'].objects():
        ob.location.y -= 0.012
    bpy.context.view_layer.update()
    light = CC.add_catchlight(face, cam)
    bpy.context.view_layer.update()
    seen = CC.catchlight_visible(face, cam, light)
    check('face', 'both eyes mirror the catchlight', all(seen.values()), seen)
    render(scene, out / 'face.png')


def groom_checks(out):
    from visual_asset_engine.modeling import groom_geometry as G

    CC, scene, face, cam = _face_scene()
    for region in G.REGIONS:
        scalp = CC.build_scalp(face, region)
        groom = CC.build_curves_groom(scalp, {'region': region}, head=face.head)
        report = CC.verify_groom_binding(scalp, groom, face.rig)
        check('groom', f'{region} curves stay rooted within 2 mm', report.passed,
              max(c['value'] for c in report.checks if c['pose'] != 'sweep'))
    scalp = bpy.data.objects['SCALP_scalp']
    paths = G.styled_paths(face.head, 8, length=0.08, seed=11)
    made = CC.build_bezier_locks(scalp, [{'name': f'lock_{i}', 'points': p} for i, p in enumerate(paths[:4])])
    made += CC.build_hair_cards(scalp, [{'name': f'card_{i}', 'points': p} for i, p in enumerate(paths[4:])])
    for ob in made:
        report = CC.verify_groom_binding(scalp, ob, face.rig)
        check('groom', f'{ob.name} stays rooted within 2 mm', report.passed,
              max(c['value'] for c in report.checks if c['pose'] != 'sweep'))
    cam.data.ortho_scale = 0.28
    render(scene, out / 'groom.png')
    made[0].modifiers.remove(made[0].modifiers['SurfaceDeform'])
    loose = CC.verify_groom_binding(scalp, made[0], face.rig)
    check('groom', 'negative: an unbound lock fails', not loose.passed, len(loose.failures))


SECTIONS = {'color': color_checks, 'lights': light_checks, 'materials': material_checks,
            'styles': style_checks, 'face': face_checks, 'groom': groom_checks}


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    out = Path(argv[argv.index('--out') + 1] if '--out' in argv else '/tmp/p08_audit')
    wanted = argv[argv.index('--only') + 1].split(',') if '--only' in argv else list(SECTIONS)
    out.mkdir(parents=True, exist_ok=True)
    for name in wanted:
        try:
            SECTIONS[name](out)
        except Exception:
            traceback.print_exc()
            check(name, 'section ran to completion', False, traceback.format_exc().strip().splitlines()[-1])
    failed = [r for r in RESULTS if not r['passed']]
    (out / 'p08_audit.json').write_text(json.dumps({'blender': list(bpy.app.version), 'sections': wanted,
                                                    'passed': len(RESULTS) - len(failed), 'failed': len(failed),
                                                    'checks': RESULTS}, indent=2))
    print(f'P08 AUDIT {len(RESULTS) - len(failed)} passed, {len(failed)} failed')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
