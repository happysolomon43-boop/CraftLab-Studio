"""Turn the W0-W6 records into one deterministic ``world-assembly-plan/v1``.

Everything that decides what ends up in a master ``.blend`` happens here, in
plain Python: the collection tree, mesh sharing, instance transforms, zone
assignment, materials, lights, the navigation collider and the budgets.
``blender_backend.py`` only carries the plan out.
"""
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from fabrication_engine.contracts import color, identifier, number, require

from .dressing import rotation

PLAN_SCHEMA = 'world-assembly-plan/v1'
SHARED = '_shared'
LAYERS = ('W0_TERRAIN', 'W1_SHELL', 'W2_KITS', 'W3_HERO', 'W4_DRESSING', 'W5_WEATHERING', 'W6_VISTAS',
          'LIGHTS')
ZONED = ('W1_SHELL', 'W2_KITS', 'W3_HERO', 'W4_DRESSING', 'W5_WEATHERING', 'LIGHTS')
WEATHERED_LAYERS = ('W0_TERRAIN', 'W1_SHELL')
WEATHERED_SUFFIX = '+weathered'
DECAL_SUFFIX, DECAL_BASE_SUFFIX = '+decal', '+decal_base'
NAV_DRESSING_MIN_HEIGHT_M = 0.2
TINT_STRENGTH = 0.35
NAME_LIMIT = 63


# ---- small maths -------------------------------------------------------------
def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def short_name(name):
    """Blender ID names stay unique after truncation because the tail carries a hash."""
    if len(name.encode()) <= NAME_LIMIT:
        return name
    head = name.encode()[:NAME_LIMIT - 11].decode(errors='ignore')
    return f'{head}~{sha256(name.encode())[:10]}'


def linear(channel):
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def hex_to_linear(value):
    r, g, b, a = color(value)
    return [round(linear(r / 255), 6), round(linear(g / 255), 6), round(linear(b / 255), 6), round(a / 255, 6)]


def kelvin_to_linear(kelvin):
    """Black-body colour (Tanner Helland fit) in scene-linear RGB."""
    t = kelvin / 100.0
    r = 255.0 if t <= 66 else 329.698727446 * (t - 60) ** -0.1332047592
    g = 99.4708025861 * math.log(t) - 161.1195681661 if t <= 66 else 288.1221695283 * (t - 60) ** -0.0755148492
    b = 255.0 if t >= 66 else 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    return [round(linear(min(max(v, 0.0), 255.0) / 255), 6) for v in (r, g, b)]


def matrix(position=(0.0, 0.0, 0.0), basis=None, scale=1.0):
    """Row-major 4x4 ``translate @ basis @ scale``."""
    m = np.eye(4)
    s = np.full(3, scale, float) if np.isscalar(scale) else np.asarray(scale, float)
    m[:3, :3] = (np.eye(3) if basis is None else np.asarray(basis, float)) * s
    m[:3, 3] = position
    return m


def _rows(m):
    return [[round(float(v), 7) + 0.0 for v in row] for row in np.asarray(m, float)]


def aim_basis(position, target):
    """Rotation whose local -Z points from ``position`` at ``target``, with +Z as world up."""
    back = np.asarray(position, float) - np.asarray(target, float)
    back /= np.linalg.norm(back)
    right = np.cross([0.0, 0.0, 1.0], back)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right)
    return np.stack([right, np.cross(back, right), back], axis=1)


def _inside(point, zone):
    x, y, z = point
    if not zone['z_min_m'] - 1e-6 <= z <= zone['z_max_m'] + 1e-6:
        return False
    polygon, inside = zone['polygon_xy_m'], False
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


# ---- the plan ----------------------------------------------------------------
class _Plan:
    def __init__(self, bible, zones, materials, masks):
        self.bible, self.zones, self.materials, self.masks = bible, zones, materials, masks
        self.meshes, self.objects, self.carriers, self.lights = {}, [], [], []
        self.used, self.names, self.collections = {}, set(), set()
        self.nav_vertices, self.nav_triangles = [], []

    def zone_at(self, point, declared=None):
        if declared is not None:
            require(any(z['id'] == declared for z in self.zones), f'Unknown zone {declared}')
            return declared
        return next((z['id'] for z in self.zones if _inside(point, z)), SHARED)

    def collection(self, layer, zone=SHARED):
        name = f'{layer}/{zone}' if layer in ZONED else layer
        entry = (layer, zone if layer in ZONED else SHARED, short_name(name))
        self.collections.add(entry)
        return entry[2]

    def name(self, name):
        name = short_name(name)
        require(name not in self.names, f'Two world objects are both named {name}')
        self.names.add(name)
        return name

    def material(self, name, layer, decal_kind=None):
        identifier(name)
        require(name in self.materials, f'No MaterialRef for material {name}')
        if layer == 'W5_WEATHERING':       # decals share a palette entry but need a soft-edged variant
            key = name + (DECAL_BASE_SUFFIX if decal_kind == 'wall_base' else DECAL_SUFFIX)
        else:
            key = name + WEATHERED_SUFFIX if self.masks and layer in WEATHERED_LAYERS else name
        self.used[key] = name
        return key

    def mesh(self, record, layer, unique=None):
        """Store a mesh once; identical geometry and materials share one datablock."""
        vertices = np.asarray(record['vertices'], float)
        triangles = np.asarray(record['triangles'], int)
        label = record.get('id', layer)
        require(vertices.ndim == 2 and vertices.shape[1] == 3 and len(vertices) >= 3
                and np.isfinite(vertices).all(), f'{label}: mesh needs finite XYZ vertices')
        require(triangles.ndim == 2 and triangles.shape[1] == 3 and len(triangles)
                and triangles.min() >= 0 and triangles.max() < len(vertices), f'{label}: invalid triangles')
        names = list(record.get('materials') or [record.get('material')])
        require(all(names), f'{label}: mesh has no material')
        slots = record.get('material_index')
        slots = [0] * len(triangles) if slots is None else [int(v) for v in slots]
        require(len(slots) == len(triangles) and all(0 <= v < len(names) for v in slots),
                f'{label}: material_index must name a slot for every triangle')
        mesh = {'vertices': (np.round(vertices, 6) + 0.0).tolist(), 'triangles': triangles.tolist(),
                'materials': [self.material(n, layer, record.get('decal_kind')) for n in names], 'material_index': slots}
        if record.get('uvs') is not None:
            uvs = np.asarray(record['uvs'], float)
            require(uvs.shape == (len(triangles), 3, 2) and np.isfinite(uvs).all(),
                    f'{label}: uvs must give three corners for every triangle')
            mesh['uvs'] = (np.round(uvs, 6) + 0.0).tolist()
        if record.get('normals') is not None:
            require(len(record['normals']) == len(vertices), f'{label}: one normal per vertex')
            mesh['normals'] = [[float(v) for v in n] for n in record['normals']]
        attributes = record.get('attributes') or {}
        if attributes:
            require(all(len(v) == len(vertices) for v in attributes.values()),
                    f'{label}: attributes need one value per vertex')
            mesh['attributes'] = {k: attributes[k] for k in sorted(attributes)}
        key = 'mesh_' + sha256(canonical([mesh, unique]))[:20]
        self.meshes.setdefault(key, mesh)
        return key

    def add(self, name, layer, zone, mesh, transform=None, *, tint=(1.0, 1.0, 1.0, 1.0), shadow=True,
            source=None, **properties):
        self.objects.append({
            'name': self.name(name), 'layer': layer, 'zone': zone, 'collection': self.collection(layer, zone),
            'mesh': mesh, 'matrix': _rows(np.eye(4) if transform is None else transform),
            'color': [float(v) for v in tint], 'visible_shadow': shadow,
            'properties': {'studio_world_layer': layer, 'studio_zone': zone,
                           'studio_source_id': source or name, **properties}})

    def collide(self, vertices, triangles, transform=None):
        v = np.asarray(vertices, float)
        if transform is not None:
            v = v @ transform[:3, :3].T + transform[:3, 3]
        start = len(self.nav_vertices)
        self.nav_vertices += (np.round(v, 6) + 0.0).tolist()
        self.nav_triangles += [[start + int(i) for i in t] for t in triangles]

    def tint(self, tint_id):
        palette = self.bible['palette_refs']
        if not tint_id or not palette:
            return (1.0, 1.0, 1.0, 1.0)
        base = hex_to_linear(palette[(tint_id - 1) % len(palette)])
        return tuple(round(1 - TINT_STRENGTH + TINT_STRENGTH * c, 6) for c in base[:3]) + (1.0,)

    def centroid(self, record):
        return np.asarray(record['vertices'], float).mean(axis=0)


def _fits(record, size, label):
    """Grounding and anti-clip were proved for a base-centred box of ``size``; the mesh must honour it."""
    v = np.asarray(record['vertices'], float)
    low, high = v.min(axis=0), v.max(axis=0)
    slack = 0.001 + 0.01 * np.asarray(size, float)
    require(abs(low[2]) <= slack[2], f'{label}: origin must be on the base (lowest z is {low[2]:.4f} m)')
    half = np.asarray(size[:2], float) / 2
    require(np.all(low[:2] >= -half - slack[:2]) and np.all(high[:2] <= half + slack[:2])
            and high[2] - low[2] <= size[2] + slack[2],
            f'{label}: mesh {np.round(high - low, 4).tolist()} m does not fit its {np.round(size, 4).tolist()} m box')


def _kit_instances(bay, kit):
    """Expand a bay of ``bays`` repeats into one transform per piece along its socket axis."""
    sockets = {s['id']: s['local_pos_m'] for s in kit['sockets']}
    require(bay['socket_a'] in sockets and bay['socket_b'] in sockets,
            f"Kit bay {bay['id']}: kit {kit['kit_id']} has no such socket pair")
    delta = np.subtract(sockets[bay['socket_b']], sockets[bay['socket_a']])
    axis = int(np.argmax(np.abs(delta)))
    count, stretch = bay['bays'], bay['stretch']
    scale, step = np.ones(3), np.zeros(3)
    if count > 1 or abs(stretch - 1) > 1e-6:
        require(abs(delta[axis]) > 1e-6 and np.abs(np.delete(delta, axis)).max() <= 1e-6,
                f"Kit bay {bay['id']}: a repeated or stretched bay needs sockets along one local axis")
        scale[axis] = stretch
        step[axis] = math.copysign(kit['grid_pitch_m'] * stretch, delta[axis])
    base = np.asarray(bay['transform_4x4'], float)
    return [base @ matrix(step * i, None, scale) for i in range(count)]


def build_plan(bible, *, terrain=None, shell=None, kits=None, kit_meshes=None, dressing=None, item_meshes=None,
               scatters=(), heroes=(), weathering=None, vistas=None, materials=None):
    """Build the plan from validated records.

    ``kits`` maps kit ids to ``kit-asset/v1`` records and ``kit_meshes`` to mesh
    dicts; ``item_meshes`` maps dressing item ids to a list of variant meshes;
    ``scatters`` are ``{'id', 'family': [meshes], 'points': scatter_points()}``.
    """
    require(terrain is not None or shell is not None, 'A world needs terrain or a shell')
    kits, kit_meshes, item_meshes = kits or {}, kit_meshes or {}, item_meshes or {}
    palette = dict((shell or {}).get('materials', {}))
    for name, value in (materials or {}).items():
        require(palette.get(name, value) == value, f'Material {name} is defined twice with different values')
        palette[name] = value
    masks = dict((weathering or {}).get('masks') or {})
    zones = list((shell or {}).get('zones', []))
    require(len({z['id'] for z in zones}) == len(zones), 'Duplicate zone id')
    require(all(z['id'] != SHARED for z in zones), f'{SHARED} is a reserved zone id')
    plan = _Plan(bible, zones, palette, masks)

    if terrain is not None:
        ground = terrain.mesh()
        uvs = np.asarray(ground['vertices'], float)[np.asarray(ground['triangles'], int)][:, :, :2]
        tile = palette.get('terrain', {}).get('tile_size_m', [1.0, 1.0])
        plan.add('W0.terrain', 'W0_TERRAIN', SHARED,
                 plan.mesh({**ground, 'material': 'terrain', 'uvs': uvs / np.asarray(tile, float)}, 'W0_TERRAIN'))
        plan.collide(ground['vertices'], ground['triangles'])
        water = terrain.water_mesh()
        if water is not None:
            plan.add('W0.water', 'W0_TERRAIN', SHARED,
                     plan.mesh({**water, 'material': 'water'}, 'W0_TERRAIN'), shadow=False)

    for record in (shell or {}).get('objects', ()):
        zone = plan.zone_at(None, record['zone_id']) if record.get('zone_id') else SHARED
        plan.add(f"W1.{record['id']}", 'W1_SHELL', zone, plan.mesh(record, 'W1_SHELL'), source=record['id'],
                 studio_role=record.get('role', ''))
        if record.get('collide', True):
            plan.collide(record['vertices'], record['triangles'])

    instances = []
    for bay in (shell or {}).get('kit_bays', ()):
        kit_id = bay['kit_asset_id']
        require(kit_id in kits and kit_id in kit_meshes, f'Kit bay {bay["id"]}: missing record or mesh for {kit_id}')
        record = kit_meshes[kit_id]
        key = plan.mesh(record, 'W2_KITS')
        collider = record.get('collider', record)
        for index, transform in enumerate(_kit_instances(bay, kits[kit_id])):
            name = f"{bay['id']}.{index:03d}"
            local = np.asarray(record['vertices'], float)
            centre = transform[:3, :3] @ local.mean(axis=0) + transform[:3, 3]
            # Kit walls often sit on a zone boundary; leaving them shared keeps both sides correct.
            zone = SHARED if record.get('boundary', True) else plan.zone_at(centre)
            plan.add(f'W2.{name}', 'W2_KITS', zone, key, transform, source=bay['id'], studio_kit=kit_id)
            plan.collide(collider['vertices'], collider['triangles'], transform)
            instances.append({**{k: bay[k] for k in ('kit_asset_id', 'socket_a', 'socket_b')},
                              'id': name, 'transform_4x4': _rows(transform)})

    mounts = []
    for record in heroes:
        if 'asset_id' in record:       # a named mount: required artwork binds to it by hero id
            mounts.append({'id': identifier(record['id']), 'asset_id': identifier(record['asset_id']),
                           'pos_m': [round(float(v), 6) for v in record.get('pos_m', (0, 0, 0))],
                           **({'surface': identifier(record['surface'])} if 'surface' in record else {})})
        transform = matrix(record.get('pos_m', (0, 0, 0)), rotation(record.get('yaw_rad', 0.0)))
        zone = plan.zone_at(record.get('pos_m', plan.centroid(record['mesh'])), record.get('zone_id'))
        name = identifier(record['id'])
        plan.add(f'W3.{name}', 'W3_HERO', zone, plan.mesh(record['mesh'], 'W3_HERO', unique=name), transform,
                 source=name, studio_tier='HERO')
        plan.collide(record['mesh']['vertices'], record['mesh']['triangles'], transform)

    grouped = {}
    for p in (dressing or {}).get('placements', ()):
        family = item_meshes.get(p['item'])
        require(family, f"No mesh for dressing item {p['item']}; a world is never published with placeholder boxes")
        variant = p['variant_idx'] % len(family)
        unscaled = [v / p['scale'] for v in p['size_m']]
        _fits(family[variant], unscaled, f"Dressing item {p['item']} variant {variant}")
        centre = [p['pos_m'][0], p['pos_m'][1], p['pos_m'][2] + p['size_m'][2] / 2]
        zone = plan.zone_at(centre, p.get('zone_id'))
        tilt = p.get('tilt_rad', (0.0, 0.0))
        transform = matrix(p['pos_m'], rotation(p['yaw_rad'], *tilt), p['scale'])
        if p['size_m'][2] >= NAV_DRESSING_MIN_HEIGHT_M:
            plan.collide(family[variant]['vertices'], family[variant]['triangles'], transform)
        if p.get('instanced') and p['layer'] == 'W4':
            grouped.setdefault((p['rule'], p['item'], zone), []).append(p)
            continue
        layer = 'W3_HERO' if p['layer'] == 'W3' else 'W4_DRESSING'
        unique = p['id'] if p['tier'] == 'HERO' else None
        extra_props = {}
        if p['layer'] == 'W3':
            extra_props['studio_dedicated_uv'] = bool(p.get('dedicated_uv', True))
            extra_props['studio_bevel_m'] = float(p.get('bevel_m', 0.006 if p['tier'] == 'HERO' else 0.004))
        plan.add(f"{p['layer']}.{p['id']}", layer, zone, plan.mesh(family[variant], layer, unique), transform,
                 tint=plan.tint(p['tint_id']), source=p['id'], studio_tier=p['tier'], **extra_props)

    # Emit grounded contact-shadow / base-dirt / footprint cards into W5_WEATHERING (+2 mm, no shadow).
    def _quad_decal(name, pos, yaw, half_w, half_l, mat_name, zone, source):
        if mat_name not in plan.materials:
            return
        c, s = math.cos(yaw), math.sin(yaw)
        z = float(pos[2]) + 0.002
        corners = [(-half_w, -half_l), (half_w, -half_l), (half_w, half_l), (-half_w, half_l)]
        verts = [[round(float(pos[0]) + c * x - s * y, 6), round(float(pos[1]) + s * x + c * y, 6), round(z, 6)]
                 for x, y in corners]
        tris = [[0, 1, 2], [0, 2, 3]]
        uvs = [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0]], [[0.0, 0.0], [1.0, 1.0], [0.0, 1.0]]]
        plan.add(name, 'W5_WEATHERING', zone,
                 plan.mesh({'vertices': verts, 'triangles': tris, 'uvs': uvs, 'material': mat_name},
                           'W5_WEATHERING'),
                 shadow=False, source=source, studio_offset_m=0.002)

    decal_mat = next((k for k in ('grime', 'dirt', 'decal_grime') if k in plan.materials), None)
    if decal_mat is not None:
        for p in (dressing or {}).get('placements', ()):
            if p.get('instanced') and p['layer'] == 'W4':
                continue
            if str(p.get('grammar', '')) in ('beam_hang', 'wall_grid'):
                continue
            sup = p.get('support') or {}
            sup_layer = str(sup.get('layer', ''))
            # Flat horizontal contact-shadow quads match upward-facing flat W1 slabs to exact 0.002 m.
            if sup_layer not in ('W1', 'W1_SHELL'):
                continue
            sup_normal = sup.get('normal')
            if sup_normal is not None and float(sup_normal[2]) < 0.9:
                continue
            g = p.get('grounding') or {}
            rad = float(g.get('contact_shadow_radius_m', 0.0))
            if rad > 0.005:
                size = p.get('size_m') or [rad * 2, rad * 2, 0.1]
                hw = max(0.01, min(rad, float(size[0]) * 0.45))
                hl = max(0.01, min(rad, float(size[1]) * 0.45))
                zone = plan.zone_at(p['pos_m'], p.get('zone_id'))
                pos_z = float(p['pos_m'][2])
                zone_match = [z for z in plan.zones if z['id'] == zone]
                if zone_match and not any(abs(pos_z - float(z.get('z_min_m', 0.0))) < 0.01 for z in zone_match):
                    continue
                if not zone_match and abs(pos_z) > 0.01:
                    continue
                _quad_decal(f"W5.cs.{p['id']}", p['pos_m'], p['yaw_rad'], hw, hl, decal_mat, zone, p['id'])
        for idx, mark in enumerate((dressing or {}).get('contact_marks', ())):
            pos = mark['pos_m']
            # Only emit flat footprint decals when strictly inside a zone slab (not on terrain/door threshold).
            zone = plan.zone_at(pos)
            if zone == SHARED or abs(float(pos[2])) > 0.01 and not any(
                abs(float(pos[2]) - float(z.get('z_min_m', 0.0))) < 0.01 for z in plan.zones if z['id'] == zone
            ):
                continue
            _quad_decal(f"W5.fp.{idx:04d}", pos, mark['yaw_rad'], 0.05, 0.10, decal_mat, zone,
                        f"footprint_{idx:04d}")

    def carrier(name, layer, zone, family, points, collides):
        prototypes = [plan.mesh(m, layer) for m in family]
        table = {'positions': [], 'rotations': [], 'scales': [], 'variants': [], 'colors': []}
        for point in points:
            tilt = point.get('tilt_rad', (0.0, 0.0))
            # Blender XYZ euler is Rz @ Ry @ Rx, the same order as dressing.rotation.
            table['positions'].append([float(v) for v in point['pos_m']])
            table['rotations'].append([float(tilt[1]), float(tilt[0]), float(point['yaw_rad'])])
            table['scales'].append(float(point['scale']))
            variant = int(point['variant_idx']) % len(family)
            table['variants'].append(variant)
            table['colors'].append(list(plan.tint(int(point.get('tint_id', 0)))))
            if collides:
                transform = matrix(point['pos_m'], rotation(point['yaw_rad'], *tilt), point['scale'])
                collider = family[variant].get('collider', family[variant])
                plan.collide(collider['vertices'], collider['triangles'], transform)
        plan.carriers.append({'name': plan.name(name), 'layer': layer, 'zone': zone,
                              'collection': plan.collection(layer, zone), 'prototypes': prototypes,
                              'points': table})

    for (rule, item, zone), points in sorted(grouped.items()):
        carrier(f'W4.scatter.{rule}.{item}.{zone}', 'W4_DRESSING', zone, item_meshes[item], points, False)
    for scatter in scatters:
        name = identifier(scatter['id'])
        family = scatter['family']
        require(family, f'Scatter {name} has no mesh family')
        if scatter['points']:
            carrier(f'W0.scatter.{name}', 'W0_TERRAIN', SHARED, family, scatter['points'],
                    all(m.get('collide', False) for m in family))

    for decal in (weathering or {}).get('decals', ()):
        zone = plan.zone_at(plan.centroid(decal))
        plan.add(f"W5.{decal['id']}", 'W5_WEATHERING', zone, plan.mesh(decal, 'W5_WEATHERING'), shadow=False,
                 source=decal['id'], studio_offset_m=decal.get('offset_m', 0.002))

    for record in (vistas or {}).get('objects', ()):
        plan.add(f"W6.{record['id']}", 'W6_VISTAS', SHARED, plan.mesh(record, 'W6_VISTAS'), source=record['id'])

    for light in (shell or {}).get('lights', ()):
        colour = light['kelvin_or_rgb']
        basis = aim_basis(light['position_m'], light['target_m']) if 'target_m' in light else None
        # A sun lights every zone, so it is never culled with one.
        zone = SHARED if light['kind'] == 'SUN' else plan.zone_at(light['position_m'], light.get('zone_id'))
        row = {'name': plan.name(f"L.{light['id']}"), 'kind': light['kind'], 'zone': zone,
               'collection': plan.collection('LIGHTS', zone),
               'matrix': _rows(matrix(light['position_m'], basis)), 'energy': float(light['power_w_or_irr']),
               'color': colour if isinstance(colour, list) else kelvin_to_linear(colour),
               'size_m': float(light['size_m'])}
        for key in ('spot_deg', 'blend', 'ies_path'):
            if key in light:
                row[key] = light[key]
        plan.lights.append(row)

    require(plan.nav_triangles, 'The world has no collision geometry')
    result = {
        'schema': PLAN_SCHEMA, 'world_id': bible['world_id'], 'seed': bible['seed'],
        'collections': [{'layer': a, 'zone': b, 'name': c}
                        for a, b, c in sorted(plan.collections, key=lambda e: (LAYERS.index(e[0]), e[1]))],
        'meshes': plan.meshes, 'objects': plan.objects, 'carriers': plan.carriers, 'lights': plan.lights,
        'materials': {key: _bridge(palette[name], masks if key.endswith(WEATHERED_SUFFIX) else None, bible['seed'],
                                   _decal(key, bible['seed']))
                      for key, name in sorted(plan.used.items())},
        'nav': {'vertices': plan.nav_vertices, 'triangles': plan.nav_triangles},
        'sky': _linear_sky((vistas or {}).get('sky')), 'mist': (vistas or {}).get('mist'),
        'zones': zones, 'kit_instances': instances, 'mounts': mounts,
        'stats': statistics(plan.meshes, plan.objects, plan.carriers),
    }
    check_budgets(result['stats'], bible['residency_budgets'])
    return result


def _linear_sky(sky):
    """Gradient skies are authored as hex colours; the backend works in scene-linear RGBA."""
    if not sky or sky['kind'] != 'stylized_gradient':
        return sky
    return {**sky, 'horizon_linear': hex_to_linear(sky['horizon']), 'zenith_linear': hex_to_linear(sky['zenith'])}


def _decal(key, seed):
    if key.endswith(DECAL_BASE_SUFFIX):
        return {'floor_contact': True, 'seed': seed % 1000}
    return {'floor_contact': False, 'seed': seed % 1000} if key.endswith(DECAL_SUFFIX) else None


def _bridge(ref, masks, seed, decal=None):
    """The P07 MaterialRef as the thin look bridge needs it (P08 replaces the bridge, not this record)."""
    preset = ref.get('preset_or_shader_graph', '')
    record = {'preset': preset, 'tile_size_m': [float(v) for v in ref.get('tile_size_m', [1.0, 1.0])],
              'textures': {k: ref[k] for k in ('base_color_tex', 'roughness_tex', 'normal_tex') if k in ref},
              'roughness': float(number(ref.get('roughness', 0.7), 0, 1, 'roughness'))}
    if preset.startswith('leaf_card:'):
        habit = preset.split(':', 1)[1]
        require(habit in ('conifer', 'broadleaf', 'shrub'), f'Unknown leaf card habit {habit}')
        record['leaf_card'] = {'habit': habit, 'seed': seed}
    require('color' in ref or 'base_color_tex' in record['textures'] or 'leaf_card' in record,
            f'Material {ref.get("id", preset)} needs a color or a base_color_tex')
    if 'color' in ref:
        record['color'] = hex_to_linear(ref['color'])
    pattern = ref.get('pattern')
    if pattern and pattern.get('kind') != 'solid':
        record['pattern'] = {'kind': pattern['kind'],
                             'joint': float(pattern['joint_width_m']) / record['tile_size_m'][1],
                             'joint_color': hex_to_linear(pattern.get('joint_color', '#8a8680'))}
    if masks:
        record['weathering'] = {k: float(v) for k, v in sorted(masks.items())}
    if decal:
        record['decal'] = decal
    return record


def statistics(meshes, objects, carriers):
    triangles = sum(len(meshes[o['mesh']]['triangles']) for o in objects)
    points = 0
    for c in carriers:
        points += len(c['points']['variants'])
        triangles += sum(len(meshes[c['prototypes'][v]]['triangles']) for v in c['points']['variants'])
    return {'objects': len(objects), 'carriers': len(carriers), 'instanced_points': points,
            'unique_meshes': len(meshes), 'resident_triangles': triangles}


def check_budgets(stats, budgets):
    require(stats['resident_triangles'] <= budgets['max_triangles'],
            f"World has {stats['resident_triangles']} triangles; the bible allows {budgets['max_triangles']}")
    require(stats['unique_meshes'] <= budgets['max_unique_meshes'],
            f"World has {stats['unique_meshes']} unique meshes; the bible allows {budgets['max_unique_meshes']}")


def pin_files(plan, root, max_tex_mb, extra_texels=0):
    """Resolve every texture, HDRI and IES path inside ``root``, hash it and hold the texture budget."""
    from PIL import Image
    root = Path(root).resolve()
    files, texels = {}, extra_texels

    def pin(name, expected=None):
        path = (root / name).resolve()
        require(path.is_relative_to(root) and path.is_file(), f'World resource is missing or escapes the project: {name}')
        digest = sha256(path.read_bytes())
        require(expected is None or digest == expected, f'World resource changed since it was approved: {name}')
        files[name] = digest
        return path

    images = set()
    for material in plan['materials'].values():
        images.update(material['textures'].values())
    for name in sorted(images):
        with Image.open(pin(name)) as image:
            texels += image.width * image.height
    sky = plan['sky']
    if sky and sky['kind'] == 'hdri':
        path = pin(sky['path'], sky['sha256'])
        if path.suffix.lower() in ('.png', '.jpg', '.jpeg'):
            with Image.open(path) as image:
                texels += image.width * image.height
        else:                     # Pillow cannot decode HDR/EXR: count the bytes on disk
            texels += path.stat().st_size // 4
    for light in plan['lights']:
        if 'ies_path' in light:
            pin(light['ies_path'])
    megabytes = texels * 4 / 1e6
    require(megabytes <= max_tex_mb, f'World textures need {megabytes:.1f} MB; the bible allows {max_tex_mb}')
    return {'files': files, 'texture_mb': round(megabytes, 3)}


def shot_selection(manifest, residency, profile='hero'):
    """Which master collections a shot links, which only light it, and which it drops."""
    require(profile in ('proxy', 'hero'), 'Shot profile is proxy or hero')
    zones = {z['id'] for z in manifest['zones']}
    groups = {k: set(residency[k]) for k in ('primary_zones', 'indirect_zones', 'culled_zones')}
    listed = set().union(*groups.values())
    require(listed == zones and sum(map(len, groups.values())) == len(zones),
            'Residency must classify every zone of this world exactly once')
    selection = {'link': [], 'indirect_only': [], 'omit': [], 'profile': profile,
                 'clay_override': profile == 'proxy'}
    for entry in manifest['collections']:
        if profile == 'proxy' and entry['layer'] not in ('W0_TERRAIN', 'W1_SHELL', 'W6_VISTAS'):
            selection['omit'].append(entry['name'])
        elif entry['zone'] == SHARED or entry['zone'] in groups['primary_zones']:
            selection['link'].append(entry['name'])
        elif entry['zone'] in groups['indirect_zones']:
            selection['indirect_only'].append(entry['name'])
        else:
            selection['omit'].append(entry['name'])
    return selection
