"""Live Blender gate for P07: publish a layered world, reopen it and check the result.

    blender --background --python tests/worlds_look/blender_world_smoke.py -- --out /tmp/p07_world

Generation and publication run in a host Python (the shell compiler needs
Shapely, which Blender does not bundle), exactly as the studio runs them; this
process then opens the saved master in real Blender and checks it. Set
``STUDIO_HOST_PYTHON`` if ``python3`` on PATH is not the studio interpreter.
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

WORLD_ID = 'smoke_house'
DOOR_W, FLOOR_TOP = 1.1, 0.0


# ---- host stage: generate and publish ----------------------------------------
def _box(name, size, **extra):
    """A closed box standing on z=0, centred in plan."""
    from world_engine import solids

    w, d, h = size
    solid = solids.box((0, 0, h / 2), (w, d, h))
    row = {'id': name, **solid, 'material': 'timber'}
    row['uvs'] = solids.box_uvs(solid, [1.0, 1.0])
    row.update(extra)
    return row


def _shell():
    walls = []
    for name, a, b in (('south', [0, 0], [15, 0]), ('east', [15, 0], [15, 6]), ('north', [15, 6], [0, 6]),
                       ('west', [0, 6], [0, 0]), ('p1', [5, 0.1], [5, 5.9]), ('p2', [10, 0.1], [10, 5.9])):
        walls.append({'id': name, 'level_id': 'ground', 'start_m': a, 'end_m': b, 'thickness_m': 0.2,
                      'material': 'plaster'})
    door = {'kind': 'door', 'width_m': DOOR_W, 'bottom_m': 0, 'height_m': 2.1,
            'frame': {'material': 'timber', 'width_m': 0.06, 'depth_m': 0.24}}
    walls[0]['openings'] = [{**door, 'id': 'front', 'center_m': 2.5},
                            {'id': 'window', 'kind': 'window', 'center_m': 7.5, 'width_m': 1.6, 'bottom_m': 0.9,
                             'height_m': 1.2, 'frame': {'material': 'timber', 'width_m': 0.05, 'depth_m': 0.22},
                             'glazing': {'material': 'glass', 'thickness_m': 0.012}}]
    walls[4]['openings'] = [{**door, 'id': 'door1', 'center_m': 2.9}]
    walls[5]['openings'] = [{**door, 'id': 'door2', 'center_m': 2.9}]
    zones = [{'id': name, 'level_id': 'ground', 'z_min_m': 0, 'z_max_m': 3,
              'polygon_xy_m': [[x0, 0.1], [x1, 0.1], [x1, 5.9], [x0, 5.9]], 'portals': portals}
             for name, x0, x1, portals in (('hall', 0.1, 4.9, ['p1.door1']),
                                           ('study', 5.1, 9.9, ['p1.door1', 'p2.door2']),
                                           ('store', 10.1, 14.9, ['p2.door2']))]
    lights = [{'id': f'lamp_{z["id"]}', 'kind': 'POINT', 'zone_id': z['id'],
               'position_m': [(z['polygon_xy_m'][0][0] + z['polygon_xy_m'][1][0]) / 2, 3.0, 2.6],
               'power_w_or_irr': 90, 'kelvin_or_rgb': 3400, 'size_m': 0.2} for z in zones]
    lights.append({'id': 'sun', 'kind': 'SUN', 'position_m': [20, -20, 20], 'target_m': [0, 0, 0],
                   'power_w_or_irr': 3.0, 'kelvin_or_rgb': 5500, 'size_m': 0.02})
    return {
        'schema': 'world-shell/v2', 'name': WORLD_ID, 'bounds_m': [-1, -1, 16, 12],
        'materials': {
            'plaster': {'preset_or_shader_graph': 'plaster', 'tile_size_m': [2, 2], 'color': '#cfc6b6'},
            'timber': {'preset_or_shader_graph': 'oak', 'tile_size_m': [1, 1], 'color': '#6e4f34'},
            'glass': {'preset_or_shader_graph': 'clear_glass', 'tile_size_m': [1, 1], 'color': '#9fc2d6'},
            'tile': {'preset_or_shader_graph': 'ceramic', 'tile_size_m': [0.4, 0.4], 'color': '#a56b4f',
                     'pattern': {'kind': 'running_bond', 'joint_width_m': 0.006, 'joint_color': '#5a4a40'}},
            'slate': {'preset_or_shader_graph': 'slate', 'tile_size_m': [0.4, 0.25], 'color': '#3f4652'}},
        'levels': [{'id': 'ground', 'z_base_m': FLOOR_TOP, 'clear_height_m': 3.0, 'slab_thickness_m': 0.25,
                    'material': 'tile', 'outline_m': [[-0.1, -0.1], [15.1, -0.1], [15.1, 6.1], [-0.1, 6.1]]}],
        'walls': walls, 'activity_zones': zones, 'lights': lights,
        'kit_bays': [{'id': 'fence', 'kit_asset_id': 'fence_kit', 'socket_a': 'a', 'socket_b': 'b', 'span_m': 12.0,
                      'level_id': 'ground', 'transform_4x4': [[1, 0, 0, 2.5], [0, 1, 0, 9.0], [0, 0, 1, -0.3],
                                                             [0, 0, 0, 1]]}],
        'roof': {'kind': 'gabled', 'pitch_deg': 28, 'ridge_axis': 'x', 'eaves_overhang_m': 0.4,
                 'soffit_thickness_m': 0.12, 'material': 'slate'}}


def _dressing(shell):
    from world_engine import dressing as D

    items = [('crate', [0.35, 0.3, 0.28], 2), ('jar', [0.14, 0.14, 0.22], 2), ('book', [0.05, 0.16, 0.22], 3),
             ('plate', [0.24, 0.24, 0.03], 1), ('frame', [0.4, 0.03, 0.3], 2), ('herb', [0.16, 0.16, 0.3], 2),
             ('tuft', [0.22, 0.22, 0.18], 3)]
    kit = {'schema': D.KIT_SCHEMA, 'id': 'house',
           'items': [{'id': i, 'size_m': s, 'variants': v, 'tints': 3} for i, s, v in items]}
    # Variants differ in height; identical meshes would rightly be merged into one datablock.
    meshes = {i: [_box(f'{i}_{k}', [s[0], s[1], s[2] * (1 - 0.12 * k)],
                       material='grass' if i == 'tuft' else 'clay' if i in ('jar', 'plate') else 'timber')
                  for k in range(v)] for i, s, v in items}
    rules = [
        {'id': 'shelf', 'grammar': 'shelf_row', 'items': ['book', 'jar'], 'count': 14, 'min_count': 8,
         'plank': {'start_m': [1.0, 5.65, 1.0], 'end_m': [3.0, 5.65, 1.0], 'depth_m': 0.3}},
        {'id': 'table', 'grammar': 'table_cluster', 'items': ['plate', 'jar'], 'count': 6, 'min_count': 3,
         'table': {'polygon_xy_m': [[6.7, 2.4], [8.3, 2.4], [8.3, 3.4], [6.7, 3.4]], 'z_m': 0.75}},
        {'id': 'corners', 'grammar': 'edge_accumulate', 'items': ['crate'], 'count': 7, 'min_count': 4,
         'edges': [{'a_m': [10.3, 5.9, 0], 'b_m': [14.7, 5.9, 0], 'inward': [0, -1, 0]}]},
        {'id': 'pictures', 'grammar': 'wall_grid', 'items': ['frame'], 'count': 4, 'min_count': 2,
         'wall': {'origin_m': [5.6, 5.9, 0], 'u_axis': [1, 0, 0], 'normal': [0, -1, 0], 'width_m': 3.8,
                  'height_m': 2.6}, 'cell_m': [0.7, 0.6]},
        {'id': 'herbs', 'grammar': 'beam_hang', 'items': ['herb'], 'count': 3, 'min_count': 2,
         'anchors_m': [[11.0, 3.0, 2.5], [12.5, 3.0, 2.5], [14.0, 3.0, 2.5]], 'drop_m': [0.0, 0.2]},
        {'id': 'meadow', 'grammar': 'biome_scatter', 'items': ['tuft'], 'count': 480, 'min_count': 440,
         'scatter': {'min_spacing_m': 0.45}}]
    camera = {'position_m': [6.0, 0.6, 1.6], 'target_m': [7.5, 3.0, 0.8], 'fov_v_deg': 45}
    walk = [[[0.8, 1.0, FLOOR_TOP], [3.0, 2.4, FLOOR_TOP], [4.4, 4.2, FLOOR_TOP]]]
    return {'kit': kit, 'rules': rules, 'item_meshes': meshes, 'camera': camera, 'actor_paths': walk}


def publish(out):
    """Runs in the host interpreter. Writes the world project and publishes it."""
    from PIL import Image

    from world_engine import terrain_env, world_project

    out = Path(out)
    project = out / 'project'
    for stale in (project, out / 'published'):       # published worlds are immutable; a smoke run starts over
        if stale.exists():
            shutil.rmtree(stale)
    project.mkdir(parents=True)
    for name, habit in (('leaf_broadleaf', 'broadleaf'), ('leaf_shrub', 'shrub')):
        image = (terrain_env.leaf_alpha(habit, 3, 128) * 255).astype('uint8')[::-1]
        Image.fromarray(image, 'RGBA').save(project / f'{name}.png')
    colours = {'ground': '#4c5a30', 'terrain': '#4c5a30', 'water': '#1d4560', 'rock': '#77736a', 'bark': '#4a3828',
               'clay': '#b4633e', 'grass': '#55702c', 'grime': '#2b231b', 'moss': '#3d5522',
               'far': '#53687e', 'pine': '#27432c'}
    materials = {k: {'id': k, 'color': v} for k, v in colours.items()}
    materials.update({name: {'id': name, 'preset_or_shader_graph': f'leaf_card:{name[5:]}'}
                      for name in ('leaf_broadleaf', 'leaf_shrub')})
    fence = _box('fence_panel', [2.0, 0.08, 1.1], material='timber')
    kit = {'schema': 'kit-asset/v1', 'kit_id': 'fence_kit', 'grid_pitch_m': 2.0, 'height_m': 1.1,
           'mesh_uri': 'kits/fence.blend', 'collider_mesh': 'kits/fence_col.obj',
           'sockets': [{'id': i, 'local_pos_m': [x, 0, 0], 'local_normal': [x, 0, 0], 'cardinal_dir': d,
                        'compatible_tags': ['fence']} for i, x, d in (('a', -1, '-X'), ('b', 1, '+X'))],
           'trim_sheet': {'atlas_uri': 'kits/trim.png', 'target_px_per_m': 256, 'actual_px_per_m': 256,
                          'strips': [{'id': 'rail', 'v0': 0, 'v1': 0.5, 'world_height_m': 1.0}]}}
    shell = _shell()
    spec = {
        'schema': world_project.SCHEMA,
        'bible': {'schema': 'world-bible/v1', 'world_id': WORLD_ID, 'units': 'metres', 'up': 'Z', 'seed': 41,
                  'scale_anchors_m': {'door': 2.1},
                  'residency_budgets': {'max_triangles': 3_000_000, 'max_unique_meshes': 400, 'max_tex_mb': 256}},
        'materials': materials,
        'terrain': {'spec': {'schema': 'terrain/v1', 'width': 81, 'height': 73, 'cell_size_m': 0.6,
                             'z_scale_m': 0.9, 'base_z_m': -1.25, 'origin_xy_m': [-16, -18],
                             'source': {'kind': 'procedural', 'feature_m': 14},
                             'erosion': {'droplets': 2000}, 'thermal': {'max_slope_tan': 0.7}},
                    'splines': [{'id': 'lane', 'kind': 'road', 'points_m': [[-14, -6], [4, -4.5], [30, -7]],
                                 'width_m': 2.6},
                                {'id': 'brook', 'kind': 'waterway', 'points_m': [[24, 22], [21, 6], [23, -15]],
                                 'width_m': 2.4, 'bed_depth_m': 0.9, 'water_depth_m': 0.6}]},
        'shell': shell,
        'kits': {'fence_kit': kit}, 'kit_meshes': {'fence_kit': fence},
        'rocks': [{'id': 'boulders', 'family': {'id': 'boulder', 'count': 3, 'radius_m': 0.45, 'material': 'rock',
                                                'subdivisions': 3},
                   'scatter': {'count': 14, 'min_spacing_m': 3.0, 'variants': 3}}],
        'foliage': [{'id': 'woods', 'family': {'id': 'oak', 'count': 3, 'habit': 'broadleaf', 'height_m': 5.0,
                                               'trunk_radius_m': 0.14, 'bark_material': 'bark',
                                               'leaf_material': 'leaf_broadleaf'},
                     'scatter': {'count': 26, 'min_spacing_m': 3.6, 'variants': 3, 'clearance_m': 0.5}},
                    {'id': 'hedge', 'family': {'id': 'bush', 'count': 3, 'habit': 'shrub', 'height_m': 0.9,
                                               'trunk_radius_m': 0.04, 'bark_material': 'bark',
                                               'leaf_material': 'leaf_shrub'},
                     'scatter': {'count': 30, 'min_spacing_m': 1.8, 'variants': 3}}],
        'heroes': [{'id': 'table', 'mesh': _box('table', [1.6, 1.0, 0.75]), 'pos_m': [7.5, 2.9, 0], 'zone_id': 'study'},
                   {'id': 'shelf', 'mesh': _box('shelf', [2.0, 0.3, 0.05]), 'pos_m': [2.0, 5.65, 0.95],
                    'zone_id': 'hall'}],
        'dressing': _dressing(shell),
        'weathering': {'masks': {'height_damp_m': 0.35},
                       'decals': [{'id': 'grime', 'kind': 'wall_base', 'material': 'grime', 'size_m': [0.9, 0.35],
                                   'count': 20},
                                  {'id': 'stain', 'kind': 'floor_stain', 'material': 'grime', 'size_m': [0.5, 0.5],
                                   'count': 6},
                                  {'id': 'moss', 'kind': 'terrain_patch', 'material': 'moss', 'size_m': [1.6, 1.2],
                                   'count': 12}]},
        'vistas': {'playable_bounds_m': [-16, -18, 32, 25], 'sky': {'kind': 'multiple_scattering',
                                                                   'sun_elevation_deg': 32, 'strength': 0.25},
                   'mist': {'start_m': 25, 'depth_m': 200, 'extinction': 0.02},
                   'rings': [{'id': 'firs', 'kind': 'treeline', 'distance_m': 14, 'height_m': [3, 7],
                              'material': 'pine'},
                             {'id': 'hills', 'kind': 'ridge', 'distance_m': 70, 'height_m': [8, 20],
                              'material': 'far'}]}}
    source = project / 'world_project.json'
    source.write_text(json.dumps(spec), encoding='utf-8')
    result = world_project.publish_project(source, out / 'published', registry=False)
    print('PUBLISHED ' + json.dumps(result))


# ---- Blender stage: reopen and verify ----------------------------------------
class Gate:
    def __init__(self):
        self.passed, self.failed = [], []

    def check(self, name, ok, detail=''):
        (self.passed if ok else self.failed).append(name)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f'  ({detail})' if detail else ''))


def _trees(bpy):
    for material in bpy.data.materials:
        if material.node_tree:
            yield f'material {material.name}', material.node_tree
    for world in bpy.data.worlds:
        if world.node_tree:
            yield f'world {world.name}', world.node_tree
    for group in bpy.data.node_groups:
        yield f'group {group.name}', group


def check_master(bpy, gate, directory, manifest):
    from mathutils import Vector

    scene = bpy.context.scene
    root = scene.collection.children.get('WORLD_ROOT')
    gate.check('WORLD_ROOT collection exists', root is not None)
    layers = {c.name for c in root.children}
    wanted = {'W0_TERRAIN', 'W1_SHELL', 'W2_KITS', 'W3_HERO', 'W4_DRESSING', 'W5_WEATHERING', 'W6_VISTAS',
              'LIGHTS', 'NAV_COLLISION'}
    gate.check('all world layers present', wanted <= layers, ','.join(sorted(wanted - layers)) or 'complete')

    nav = bpy.data.objects.get('NAV_COLLISION')
    gate.check('NAV_COLLISION hidden from render',
               nav is not None and nav.hide_render and bool(nav.get('studio_nav_collider'))
               and root.children['NAV_COLLISION'].hide_render)

    broken = [f'{label}: {link.from_node.name}->{link.to_node.name}' for label, tree in _trees(bpy)
              for link in tree.links if not link.is_valid]
    undefined = [f'{label}: {n.name}' for label, tree in _trees(bpy) for n in tree.nodes
                 if n.bl_idname == 'NodeUndefined']
    gate.check('every node link is valid', not broken and not undefined, '; '.join((broken + undefined)[:4]))
    missing = [i.name for i in bpy.data.images if i.source == 'FILE' and not i.packed_file and i.size[0] == 0
               and not Path(bpy.path.abspath(i.filepath)).is_file()]
    gate.check('every texture resolves', not missing, ','.join(missing[:4]))

    plan = json.loads((directory / 'plan.json').read_text(encoding='utf-8'))
    single = [r for r in plan['objects'] if r['collection'].startswith('W4_DRESSING')]
    carried = [r for r in plan['carriers'] if r['collection'].startswith('W4_DRESSING')]
    keys = {r['mesh'] for r in single} | {k for r in carried for k in r['prototypes']}
    total = len(single) + sum(len(r['points']['positions']) for r in carried)
    built = [o for c in root.children['W4_DRESSING'].children_recursive for o in c.objects if not o.modifiers]
    shared = {o.data.name for o in built}
    gate.check('400+ W4 props share at most 15 mesh datablocks',
               total >= 400 and len(keys) <= 15 and len(shared) <= len(keys) and len(built) == len(single),
               f'{total} props, {len(keys)} planned meshes, {len(shared)} in linked objects')

    depsgraph = bpy.context.evaluated_depsgraph_get()
    instances = sum(1 for i in depsgraph.object_instances if i.is_instance)
    expected = manifest['stats']['instanced_points']
    gate.check('geometry-nodes carriers instance every point', instances == expected,
               f'{instances} instances for {expected} points')

    decals = [o for o in bpy.data.objects if o.name.startswith('W5.')]
    gate.check('decal cards cast no shadow', bool(decals) and all(not o.visible_shadow for o in decals),
               f'{len(decals)} cards')
    offsets = _decal_offsets(bpy, decals)
    bad = [d for d in offsets if not abs(d - 0.002) <= 0.0002]
    gate.check('decal cards sit 0.002 +/- 0.0002 m along the normal', bool(offsets) and not bad,
               f'{len(offsets)} faces, {len(bad)} off, range '
               f'{min(offsets, default=0):.5f}..{max(offsets, default=0):.5f}')
    opaque = []
    for ob in decals:
        shader = next(n for n in ob.data.materials[0].node_tree.nodes if n.bl_idname == 'ShaderNodeBsdfPrincipled')
        if not shader.inputs['Alpha'].is_linked:
            opaque.append(ob.name)
    gate.check('decal cards are soft-edged, not painted rectangles', not opaque, ','.join(opaque[:4]))

    cards = {o.name.split('.')[2] for o in decals if o.name.startswith('W5.grounding.')}
    gate.check('props and footfalls are rooted with contact, grime, print and wear cards',
               cards == {'contact', 'dirt', 'footprint', 'wear'}, ','.join(sorted(cards)))
    grimed = [m.name for m in bpy.data.materials if '+base_dirt_' in m.name
              and any(n.bl_idname == 'ShaderNodeTexCoord' for n in m.node_tree.nodes)]
    gate.check('dressed props carry base grime in their own coordinates', bool(grimed), f'{len(grimed)} materials')
    gate.check('footfall dust cues are recorded for the effects stage',
               bool(manifest['footfall_cues']), f"{len(manifest['footfall_cues'])} cues")

    depsgraph = bpy.context.evaluated_depsgraph_get()
    gaps = []
    for step in range(48):                       # just beyond the terrain, before the horizon rings
        angle = math.tau * step / 48
        x, y = 8.0 + 34.0 * math.cos(angle), 3.5 + 34.0 * math.sin(angle)
        hit, _, _, _, found, _ = bpy.context.scene.ray_cast(depsgraph, (x, y, 60.0), (0, 0, -1))
        if not hit or not found.name.startswith(('W6.', 'W0.')):
            gaps.append(step)
    gate.check('ground continues from the terrain edge to the horizon', not gaps, f'{len(gaps)} of 48 rays miss')

    floor = min(manifest['levels'], key=lambda v: v['z_base_m'])
    ground = [o for o in bpy.data.objects if o.name.startswith('W0.terrain') and o.type == 'MESH']
    xs, ys = [p[0] for p in floor['outline_m']], [p[1] for p in floor['outline_m']]
    rim = [(x, y) for t in (i / 24 for i in range(25)) for x, y in (
        (min(xs) + t * (max(xs) - min(xs)), min(ys) - 0.05), (min(xs) + t * (max(xs) - min(xs)), max(ys) + 0.05),
        (min(xs) - 0.05, min(ys) + t * (max(ys) - min(ys))), (max(xs) + 0.05, min(ys) + t * (max(ys) - min(ys))))]
    drops = []
    for x, y in rim:
        hits = []
        for obj in ground:
            inverse = obj.matrix_world.inverted()
            hit, at, _, _ = obj.ray_cast(inverse @ Vector((x, y, floor['z_base_m'] + 20)),
                                         inverse.to_3x3() @ Vector((0, 0, -1)))
            if hit:
                hits.append((obj.matrix_world @ at).z)
        drops.append(floor['z_base_m'] - max(hits) if hits else math.inf)
    gate.check('the lowest floor meets the ground all the way round',
               bool(ground) and -0.05 < min(drops) and max(drops) < 0.22
               and any(g['graded'] for g in manifest['grading']),
               f'ground {min(drops):.3f} to {max(drops):.3f} m below the floor')

    empty = [o.name for o in bpy.data.objects if o.type == 'MESH' and not o.data.polygons
             and not o.modifiers and o.name != 'NAV_COLLISION']
    gate.check('no empty meshes were published', not empty, ','.join(empty[:4]))


def _decal_offsets(bpy, decals):
    """Distance from each decal face back to the nearest surface it was cut from, along its normal."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    vertices, faces = [], []
    for ob in bpy.data.objects:
        if ob.type != 'MESH' or not (ob.name.startswith(('W0.terrain', 'W1.', 'W2.')) or ob.name in ('W3.table', 'W3.shelf')):
            continue
        start = len(vertices)
        vertices += [ob.matrix_world @ v.co for v in ob.data.vertices]
        faces += [[start + i for i in p.vertices] for p in ob.data.polygons]
    tree = BVHTree.FromPolygons(vertices, faces)
    out = []
    for ob in decals:
        normal_matrix = ob.matrix_world.to_3x3()
        for polygon in ob.data.polygons:
            normal = (normal_matrix @ polygon.normal).normalized()
            centre = ob.matrix_world @ Vector(polygon.center)
            hit = tree.ray_cast(centre + normal * 0.01, -normal, 0.05)
            out.append(hit[3] - 0.01 if hit[0] is not None else math.inf)
    return out


def check_shot(bpy, gate, master, manifest, profile, camera, out, samples):
    """Link the master the way a shot does, check residency, then render one frame."""
    from mathutils import Vector

    from world_engine import assembly_plan, blender_backend

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    residency = {'primary_zones': ['hall'], 'indirect_zones': ['study'], 'culled_zones': ['store']}
    selection = assembly_plan.shot_selection(manifest, residency, profile)
    shot = blender_backend.link_shot(bpy, master, selection, scene)
    linked = {c.name for c in shot.children}
    layer = scene.view_layers[0].layer_collection.children[shot.name]
    gate.check(f'{profile}: culled zone is never loaded',
               not any(name.endswith('/store') for name in linked)
               and not any(o.get('studio_zone') == 'store' for o in scene.objects))
    if profile == 'hero':
        indirect = [layer.children[n] for n in selection['indirect_only']]
        gate.check('hero: indirect zone collections only bounce light',
                   bool(indirect) and all(c.indirect_only for c in indirect)
                   and not any(c.indirect_only for c in layer.children if c.name in selection['link']))
    else:
        clay = scene.view_layers[0].material_override
        gate.check('proxy: terrain, shell and vistas only, under clay',
                   clay is not None and {n.split('/')[0] for n in linked} <= {'W0_TERRAIN', 'W1_SHELL', 'W6_VISTAS'})

    position, target, lens = camera
    cam = bpy.data.objects.new('cam', bpy.data.cameras.new('cam'))
    scene.collection.objects.link(cam)
    cam.location = position
    cam.rotation_euler = (Vector(target) - Vector(position)).to_track_quat('-Z', 'Y').to_euler()
    cam.data.lens = lens
    scene.camera = cam
    stats = render(bpy, scene, out, samples)
    gate.check(f'{profile}: frame is neither black nor missing-texture magenta',
               stats['mean'] > 0.04 and stats['spread'] > 0.04 and stats['magenta'] < 0.002,
               f"mean {stats['mean']:.3f} spread {stats['spread']:.3f} magenta {stats['magenta']:.4f}")


def render(bpy, scene, path, samples):
    import numpy as np

    scene.render.engine = 'CYCLES'
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.transparent_max_bounces = 32
    scene.render.resolution_x, scene.render.resolution_y = 768, 432
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(str(path))
    pixels = np.empty(image.size[0] * image.size[1] * 4, np.float32)
    image.pixels.foreach_get(pixels)
    rgb = pixels.reshape(-1, 4)[:, :3]
    luma = rgb @ (0.2126, 0.7152, 0.0722)
    magenta = ((rgb[:, 0] > 0.8) & (rgb[:, 2] > 0.8) & (rgb[:, 1] < 0.25)).mean()
    return {'mean': float(luma.mean()), 'spread': float(luma.std()), 'magenta': float(magenta)}


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default='/tmp/p07_world')
    parser.add_argument('--samples', type=int, default=16)
    parser.add_argument('--keep', action='store_true', help='reuse an already published world')
    parser.add_argument('--publish-only', action='store_true')
    parser.add_argument('--no-render', action='store_true')
    args = parser.parse_args(argv)
    out = Path(args.out).resolve()
    if args.publish_only:
        publish(out)
        return 0
    import bpy

    directory = out / 'published' / 'masters' / f'world_{WORLD_ID}'
    if not (args.keep and (directory / 'world_assembly.json').is_file()):
        host = os.environ.get('STUDIO_HOST_PYTHON') or shutil.which('python3')
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        env.setdefault('BLENDER', bpy.app.binary_path or shutil.which('blender') or '')
        done = subprocess.run([host, str(Path(__file__).resolve()), '--publish-only', '--out', str(out)],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=1500)
        print(done.stdout[-1500:])
        if done.returncode:
            print(done.stderr[-4000:])
            raise SystemExit('publication failed')
    gate = Gate()
    manifest = json.loads((directory / 'world_assembly.json').read_text(encoding='utf-8'))
    master = directory / manifest['blend']['name']
    bpy.ops.wm.open_mainfile(filepath=str(master), load_ui=False)
    check_master(bpy, gate, directory, manifest)
    if not args.no_render:
        stats = render_master(bpy, out / 'exterior.png', args.samples)
        gate.check('master renders with its sky and materials',
                   stats['mean'] > 0.08 and stats['spread'] > 0.05 and stats['magenta'] < 0.002,
                   f"mean {stats['mean']:.3f} spread {stats['spread']:.3f}")
        inside = ([0.5, 0.7, 1.7], [4.6, 3.6, 0.9], 18)
        check_shot(bpy, gate, master, manifest, 'hero', inside, out / 'hero.png', args.samples)
        check_shot(bpy, gate, master, manifest, 'proxy', inside, out / 'proxy.png', max(4, args.samples // 4))
    report = {'passed': gate.passed, 'failed': gate.failed, 'blender': list(bpy.app.version),
              'stats': manifest['stats']}
    (out / 'smoke_report.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
    print(f'SMOKE {len(gate.passed)} passed, {len(gate.failed)} failed')
    return 1 if gate.failed else 0


def render_master(bpy, path, samples):
    from mathutils import Vector

    scene = bpy.context.scene
    cam = bpy.data.objects.new('smoke_cam', bpy.data.cameras.new('smoke_cam'))
    scene.collection.objects.link(cam)
    cam.location = (-9.0, -17.0, 8.0)
    cam.rotation_euler = (Vector((8.0, 3.0, 0.8)) - cam.location).to_track_quat('-Z', 'Y').to_euler()
    cam.data.lens = 30
    scene.camera = cam
    return render(bpy, scene, path, samples)


if __name__ == '__main__':
    code = main(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:])
    if code:
        raise SystemExit(code)
