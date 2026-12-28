"""Live P08 gate: render and measure inside Blender.

    blender --background --python tests/worlds_look/blender_p08_audit.py -- --out /tmp/p08_audit [--only color,lights]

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


SECTIONS = {'color': color_checks, 'lights': light_checks, 'materials': material_checks}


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
