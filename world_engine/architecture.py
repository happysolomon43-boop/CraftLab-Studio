"""Metric architecture compiler: ``world-shell/v2`` (metres, right-handed, Z up).

``compile_shell`` turns an authored shell into closed triangle meshes, lights,
activity zones, kit bays and traversal links. It builds no Blender nodes and
reads no registry; ``MaterialRef`` entries are passed through for the look layer.
"""
import copy
import hashlib
import json
import math
from pathlib import Path

from fabrication_engine.contracts import color, fields, identifier, integer, number, require, text, vector

from . import solids
from .forms import compile_form

SCHEMA = 'world-shell/v2'
MAX_OBJECTS = 2048
MAX_TRIANGLES = 600_000
CLEARANCE = 0.01
HEADROOM = 2.0
SPAN = 2000.0
LIGHT_KINDS = ('POINT', 'AREA', 'SPOT', 'SUN')
ROOF_KINDS = ('flat', 'shed', 'gabled', 'hipped', 'curved_barrel', 'curved_dome')
PATTERNS = ('solid', 'grid', 'running_bond')
CARDINALS = ('left', 'right')


def fingerprint(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _no_studs(value, where='spec'):
    if isinstance(value, dict):
        for key, item in value.items():
            require('stud' not in str(key).lower().replace('study', ''),
                    f'{where}.{key}: world-shell/v2 is metric; stud units belong to the legacy adapter')
            _no_studs(item, f'{where}.{key}')
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _no_studs(item, f'{where}[{i}]')


def _rows(value, limit, label, minimum=0):
    require(isinstance(value, list) and minimum <= len(value) <= limit, f'Invalid {label} count')
    return value


def _point2(value, label):
    return vector(value, 2, -SPAN, SPAN, label)


def _point3(value, label):
    return vector(value, 3, -SPAN, SPAN, label)


def _polygon(value, label):
    points = [_point2(p, label) for p in _rows(value, 128, label, 3)]
    from shapely.geometry import Polygon
    shape = Polygon(points)
    require(shape.is_valid and shape.area > 1e-4, f'{label}: needs a simple polygon with area')
    if not shape.exterior.is_ccw:
        points.reverse()
    return points


def _rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


class _Shell:
    def __init__(self, spec, kits):
        _no_studs(spec)
        require(isinstance(spec, dict) and spec.get('schema') == SCHEMA, f'Expected schema {SCHEMA}')
        fields(spec, ('schema', 'name', 'bounds_m', 'materials', 'levels'),
               ('walls', 'roof', 'stairwells', 'balconies', 'activity_zones', 'kit_bays', 'lights', 'forms'),
               'world shell')
        self.spec = spec
        self.kits = kits or {}
        self.name = identifier(spec['name'])
        x0, y0, x1, y1 = vector(spec['bounds_m'], 4, -SPAN, SPAN, 'bounds_m')
        require(x1 - x0 >= 0.5 and y1 - y0 >= 0.5, 'Empty or reversed bounds_m')
        self.bounds = (x0, y0, x1, y1)
        self.objects, self.ids, self.triangles = [], set(), 0
        self.openings, self.links, self.forms = [], [], []
        self.levels, self.walls = {}, {}
        self.materials = self._materials(spec['materials'])
        self.used = set()

    # ---- shared -----------------------------------------------------------
    def _materials(self, raw):
        require(isinstance(raw, dict) and 1 <= len(raw) <= 128, 'Invalid material palette')
        result = {}
        for name, value in sorted(raw.items()):
            identifier(name)
            fields(value, ('preset_or_shader_graph', 'tile_size_m'),
                   ('color', 'base_color_tex', 'roughness_tex', 'normal_tex', 'triplanar_scale_m', 'wear_tags',
                    'pattern'), f'material {name}')
            item = {'id': name, 'preset_or_shader_graph': text(value['preset_or_shader_graph'], 'material preset', 256),
                    'tile_size_m': vector(value['tile_size_m'], 2, 0.01, 100, f'{name} tile_size_m'),
                    'triplanar_scale_m': number(value.get('triplanar_scale_m', 1.0), 0.01, 100, 'triplanar_scale_m'),
                    'wear_tags': [identifier(t) for t in _rows(value.get('wear_tags', []), 16, 'wear tags')]}
            if 'color' in value:
                color(value['color'])
                item['color'] = value['color']
            for key in ('base_color_tex', 'roughness_tex', 'normal_tex'):
                if key in value:
                    item[key] = self._relative(value[key], key)
            if 'pattern' in value:
                p = fields(value['pattern'], ('kind',), ('joint_width_m', 'joint_color'), f'{name} pattern')
                require(p['kind'] in PATTERNS, 'Unknown pattern kind')
                if p['kind'] != 'solid':
                    require('joint_width_m' in p, 'Patterned finish needs joint_width_m')
                    number(p['joint_width_m'], 0.0005, min(item['tile_size_m']) / 3, 'joint_width_m')
                    if 'joint_color' in p:
                        color(p['joint_color'])
                item['pattern'] = dict(p)
            result[name] = item
        return result

    @staticmethod
    def _relative(value, label):
        value = text(value, label, 512)
        path = Path(value)
        require(not path.is_absolute() and '..' not in path.parts and '\\' not in value and ':' not in value,
                f'{label}: expected a relative path inside the project')
        return value

    def material(self, name):
        identifier(name)
        require(name in self.materials, 'Unknown material ' + name)
        self.used.add(name)
        return name

    def add(self, name, role, solid, material, *, level=None, zone=None, walkable=False, collide=True,
            uv_origin=(0.0, 0.0, 0.0), uv_yaw=0.0, uvs=None, **extra):
        require(name not in self.ids, 'Duplicate component ' + name)
        require(len(self.objects) < MAX_OBJECTS, 'Object budget exceeded')
        self.triangles += len(solid['triangles'])
        require(self.triangles <= MAX_TRIANGLES, 'Triangle budget exceeded')
        self.ids.add(name)
        row = {'id': name, 'kind': 'mesh', 'layer': 'W1', 'role': role, 'level_id': level, 'zone_id': zone,
               'material': self.material(material), 'walkable': walkable, 'collide': collide,
               'vertices': solid['vertices'], 'triangles': solid['triangles']}
        row['uvs'] = uvs if uvs is not None else solids.box_uvs(
            solid, self.materials[material]['tile_size_m'], uv_origin, uv_yaw)
        row.update(extra)
        self.objects.append(row)
        return row

    # ---- levels -----------------------------------------------------------
    def read_levels(self):
        previous = None
        for raw in _rows(self.spec['levels'], 16, 'levels', 1):
            fields(raw, ('id', 'z_base_m', 'clear_height_m', 'slab_thickness_m', 'material'),
                   ('cutouts', 'outline_m', 'zone_id'), 'level')
            name = identifier(raw['id'])
            require(name not in self.levels, 'Duplicate level id')
            x0, y0, x1, y1 = self.bounds
            level = {'id': name, 'z': number(raw['z_base_m'], -500, 1000, 'z_base_m'),
                     'clear': number(raw['clear_height_m'], 1.8, 30, 'clear_height_m'),
                     'slab': number(raw['slab_thickness_m'], 0.02, 2.0, 'slab_thickness_m'),
                     'material': raw['material'],
                     'outline': _polygon(raw['outline_m'], 'outline_m') if 'outline_m' in raw
                     else _rect(x0, y0, x1, y1),
                     'cutouts': [_polygon(c, 'cutout') for c in _rows(raw.get('cutouts', []), 32, 'cutouts')]}
            if previous is not None:
                require(level['z'] - level['slab'] >= previous['z'] + previous['clear'] - 1e-6,
                        f"Level {name} overlaps the clear height of {previous['id']}")
            previous = level
            self.levels[name] = level

    def level(self, name):
        require(name in self.levels, f'Unknown level {name}')
        return self.levels[name]

    # ---- walls ------------------------------------------------------------
    def wall(self, raw):
        fields(raw, ('id', 'level_id', 'start_m', 'end_m', 'thickness_m', 'material'),
               ('height_m', 'openings', 'baseboard', 'cornice', 'panel'), 'wall')
        name = identifier(raw['id'])
        require(name not in self.walls, 'Duplicate wall id')
        level = self.level(raw['level_id'])
        a, b = _point2(raw['start_m'], 'start_m'), _point2(raw['end_m'], 'end_m')
        x0, y0, x1, y1 = self.bounds
        for p in (a, b):
            require(x0 - 1e-6 <= p[0] <= x1 + 1e-6 and y0 - 1e-6 <= p[1] <= y1 + 1e-6,
                    'Wall endpoint outside bounds_m: ' + name)
        length = math.dist(a, b)
        require(length >= 0.3, 'Wall too short: ' + name)
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        n = (-u[1], u[0])
        yaw = math.degrees(math.atan2(u[1], u[0]))
        height = number(raw.get('height_m', level['clear']), 0.2, level['clear'], 'wall height_m')
        thickness = number(raw['thickness_m'], 0.02, 2.0, 'wall thickness_m')
        base, top = level['z'], level['z'] + height
        wall = {'id': name, 'level': level['id'], 'start': a, 'u': u, 'n': n, 'yaw': yaw, 'length': length,
                'thickness': thickness, 'height': height, 'material': raw['material'], 'openings': []}
        self.walls[name] = wall

        def world(x, across, z):
            return (a[0] + u[0] * x + n[0] * across, a[1] + u[1] * x + n[1] * across, z)

        opening_rows = []
        seen = set()
        for o in _rows(raw.get('openings', []), 64, 'wall openings'):
            fields(o, ('id', 'kind', 'center_m', 'width_m', 'bottom_m', 'height_m'),
                   ('frame', 'glazing', 'leaf'), 'opening')
            oid = identifier(o['id'])
            require(oid not in seen, 'Duplicate opening id')
            seen.add(oid)
            kind = o['kind']
            require(kind in ('door', 'window', 'passage'), 'Unknown opening kind')
            width = number(o['width_m'], 0.2, length, 'opening width_m')
            centre = number(o['center_m'], 0, length, 'opening center_m')
            sill = number(o['bottom_m'], 0, height, 'opening bottom_m')
            rise = number(o['height_m'], 0.2, height, 'opening height_m')
            rect = (centre - width / 2, centre + width / 2, base + sill, base + sill + rise)
            require(rect[0] >= CLEARANCE and rect[1] <= length - CLEARANCE and rect[3] <= top - CLEARANCE,
                    f'Opening {name}.{oid} leaves the wall')
            if kind == 'window':
                require(sill >= CLEARANCE, f'Window {name}.{oid} needs a sill above the floor')
            else:
                require(sill == 0, f'{kind} {name}.{oid} must start at its level floor')
            for other, previous in opening_rows:
                p = previous['rect']
                require(rect[0] >= p[1] + CLEARANCE - 1e-9 or rect[1] <= p[0] - CLEARANCE + 1e-9
                        or rect[2] >= p[3] + CLEARANCE - 1e-9 or rect[3] <= p[2] - CLEARANCE + 1e-9,
                        f'Openings {name}.{oid} and {name}.{other} overlap')
            row = {'wall': name, 'id': oid, 'kind': kind, 'rect': rect, 'level_id': level['id']}
            opening_rows.append((oid, row))
            wall['openings'].append(rect)
            self.openings.append(row)

        # A full-height wall runs up past the slab above, so storeys meet without a slot in the facade.
        above = [v['z'] for v in self.levels.values() if v['z'] > base]
        crest = min(above) if above and height >= level['clear'] - 1e-9 else top
        solid = solids.perforated_wall(length, base, crest, thickness, wall['openings'], world, name)
        self.add(name, 'wall', solid, raw['material'], level=level['id'], uv_origin=(a[0], a[1], base), uv_yaw=yaw)
        for (oid, row), o in zip(opening_rows, raw.get('openings', [])):
            self.joinery(wall, world, level, row, o)
        for key in ('baseboard', 'cornice', 'panel'):
            if key in raw:
                self.trim(wall, world, level, key, raw[key])

    def part(self, wall, world, name, role, x0, x1, z0, z1, material, depth, offset=0.0, **extra):
        if x1 - x0 <= 1e-6 or z1 - z0 <= 1e-6:
            return None
        centre = world((x0 + x1) / 2, offset, (z0 + z1) / 2)
        solid = solids.box(centre, (x1 - x0, depth, z1 - z0), wall['yaw'])
        return self.add(name, role, solid, material, level=wall['level'],
                        uv_origin=world(0, 0, self.levels[wall['level']]['z']), uv_yaw=wall['yaw'], **extra)

    def joinery(self, wall, world, level, row, o):
        x0, x1, z0, z1 = row['rect']
        name = f"{wall['id']}_{row['id']}"
        t, frame = wall['thickness'], 0.0
        if 'frame' in o:
            f = fields(o['frame'], ('material', 'width_m', 'depth_m'), ('bevel_m',), 'opening frame')
            frame = number(f['width_m'], 0.01, min((x1 - x0) / 3, (z1 - z0) / 3), 'frame width_m')
            depth = number(f['depth_m'], 0.01, t + 0.5, 'frame depth_m')
            bevel = number(f.get('bevel_m', 0.0), 0.0, min(0.15, frame / 2, depth / 2), 'frame bevel_m')
            m = f['material']
            head = z1 - frame
            # Jambs and head sit inside the opening, so the reported clear aperture is honest.
            self.part(wall, world, name + '_jamb_l', 'frame', x0, x0 + frame, z0, z1, m, depth, bevel_m=bevel)
            self.part(wall, world, name + '_jamb_r', 'frame', x1 - frame, x1, z0, z1, m, depth, bevel_m=bevel)
            self.part(wall, world, name + '_head', 'frame', x0 + frame, x1 - frame, head, z1, m, depth, bevel_m=bevel)
            if row['kind'] == 'window':
                self.part(wall, world, name + '_sill', 'frame', x0 + frame, x1 - frame, z0, z0 + frame, m, depth,
                          bevel_m=bevel)
        row['clear'] = (x0 + frame, x1 - frame, z0 + (frame if row['kind'] == 'window' else 0.0), z1 - frame)
        if 'glazing' in o:
            require(row['kind'] == 'window', 'Glazing belongs to a window, not a traversable opening')
            g = fields(o['glazing'], ('material', 'thickness_m'), ('mullions', 'mullion_material', 'mullion_width_m'),
                       'glazing')
            gt = number(g['thickness_m'], 0.003, t, 'glazing thickness_m')
            self.part(wall, world, name + '_glass', 'glass', x0 + frame, x1 - frame, z0 + frame, z1 - frame,
                      g['material'], gt)
            count = integer(g.get('mullions', 0), 0, 32, 'mullion count')
            require(count == 0 or {'mullion_material', 'mullion_width_m'} <= set(g), 'Mullion material and width required')
            require(count or not set(g) & {'mullion_material', 'mullion_width_m'}, 'Unused mullion fields')
            if count:
                pitch = (x1 - x0 - 2 * frame) / (count + 1)
                mw = number(g['mullion_width_m'], 0.005, pitch / 2, 'mullion width_m')
                for i in range(count):
                    cx = x0 + frame + (i + 1) * pitch
                    self.part(wall, world, f'{name}_mullion_{i}', 'mullion', cx - mw / 2, cx + mw / 2,
                              z0 + frame, z1 - frame, g['mullion_material'], max(gt + 0.01, 0.03))
        if 'leaf' in o:
            self.leaf(wall, world, row, o['leaf'], name, frame)
        if row['kind'] != 'window':
            mid = (x0 + x1) / 2
            reach = t / 2 + 0.45
            start, goal = world(mid, -reach, level['z']), world(mid, reach, level['z'])
            self.links.append({'kind': 'door' if row['kind'] == 'door' else 'passage',
                               'id': f"{wall['id']}.{row['id']}", 'level_id': level['id'],
                               'from_m': [round(v, 6) for v in start], 'to_m': [round(v, 6) for v in goal],
                               'width_m': round(row['clear'][1] - row['clear'][0], 6),
                               'clear_height_m': round(row['clear'][3] - row['clear'][2], 6)})

    def leaf(self, wall, world, row, raw, name, frame):
        require(row['kind'] == 'door', 'Only a door can carry a leaf')
        r = fields(raw, ('material', 'thickness_m', 'hinge', 'angle_deg'), ('gap_m', 'handle'), 'door leaf')
        x0, x1, z0, z1 = row['rect']
        thick = number(r['thickness_m'], 0.01, 0.3, 'leaf thickness_m')
        gap = number(r.get('gap_m', max(0.003, thick / 2)), 0.001, 0.1, 'leaf gap_m')
        require(r['hinge'] in ('start', 'end'), 'Invalid door hinge')
        require(gap >= thick / 2 - 1e-9, 'Leaf gap must be at least half its thickness to swing clear of the jamb')
        angle = number(r['angle_deg'], -110, 110, 'door angle_deg')
        width = x1 - x0 - 2 * frame - 2 * gap
        height = z1 - z0 - frame - 2 * gap
        require(width > 0.2 and height > 0.2, 'Door leaf cannot fit its frame')
        sign = 1 if r['hinge'] == 'start' else -1
        hinge = x0 + frame + gap if sign == 1 else x1 - frame - gap
        ca, sa = math.cos(math.radians(angle)), math.sin(math.radians(angle))

        def swung(x, across, z):
            return world(hinge + ca * x - sa * across, sa * x + ca * across, z)

        yaw = wall['yaw'] + angle
        solid = solids.box(swung(sign * width / 2, 0, z0 + gap + height / 2), (width, thick, height), yaw)
        pivot = world(hinge, 0, z0)
        # A posed leaf is a movable part: navigation uses the door link, not this collider.
        self.add(name + '_leaf', 'door_leaf', solid, r['material'], level=wall['level'], collide=False,
                 uv_origin=pivot, uv_yaw=yaw, hinge_m=[round(v, 6) for v in pivot], angle_deg=angle)
        if 'handle' in r:
            h = fields(r['handle'], ('material', 'height_m'), label='door handle')
            hz = number(h['height_m'], gap + 0.1, height - 0.1, 'handle height_m') + z0
            hx = sign * (width - min(0.08, width / 4))
            for side, tag in ((-1, 'a'), (1, 'b')):
                knob = solids.box(swung(hx, side * (thick / 2 + 0.03), hz), (0.12, 0.04, 0.04), yaw)
                self.add(f'{name}_handle_{tag}', 'handle', knob, h['material'], level=wall['level'], collide=False)

    def trim(self, wall, world, level, key, raw):
        r = fields(raw, ('material', 'height_m', 'depth_m', 'side'),
                   ('bevel_m', 'bottom_m') if key == 'panel' else ('bevel_m',), key)
        rise = number(r['height_m'], 0.005, wall['height'], 'trim height_m')
        depth = number(r['depth_m'], 0.003, 0.5, 'trim depth_m')
        bevel = number(r.get('bevel_m', 0.0), 0.0, min(0.15, depth / 2, rise / 2), 'trim bevel_m')
        require(r['side'] in ('left', 'right', 'both'), 'Invalid trim side')
        bottom = {'baseboard': 0.0, 'cornice': wall['height'] - rise}.get(key)
        if bottom is None:
            bottom = number(r.get('bottom_m', 0.0), 0, wall['height'] - rise, 'panel bottom_m')
        z0, z1 = level['z'] + bottom, level['z'] + bottom + rise
        # Split the band around every opening whose vertical interval it crosses.
        blocked = sorted((o[0], o[1]) for o in wall['openings'] if z0 < o[3] and z1 > o[2])
        pieces, cursor = [], 0.0
        for a, b in blocked:
            if a > cursor:
                pieces.append((cursor, a))
            cursor = max(cursor, b)
        pieces.append((cursor, wall['length']))
        for side, sign in (('left', 1), ('right', -1)):
            if r['side'] in (side, 'both'):
                for i, (a, b) in enumerate(pieces):
                    self.part(wall, world, f"{wall['id']}_{key}_{side}_{i}", key, a, b, z0, z1, r['material'],
                              depth, sign * (wall['thickness'] + depth) / 2, bevel_m=bevel)

    def junctions(self):
        from shapely.geometry import Polygon

        def footprint(w, a=0.0, b=None):
            b = w['length'] if b is None else b
            s, u, n, t = w['start'], w['u'], w['n'], w['thickness'] / 2
            return Polygon([(s[0] + u[0] * x + n[0] * d, s[1] + u[1] * x + n[1] * d)
                            for x, d in ((a, -t), (b, -t), (b, t), (a, t))])

        walls = list(self.walls.values())
        for i, w in enumerate(walls):
            for v in walls[i + 1:]:
                if w['level'] != v['level'] or footprint(w).intersection(footprint(v)).area <= 1e-6:
                    continue
                require(abs(w['u'][0] * v['u'][1] - w['u'][1] * v['u'][0]) > 0.01,
                        f"Overlapping parallel walls: {w['id']} / {v['id']}")
                for a, b in ((w, v), (v, w)):
                    for o in a['openings']:
                        require(footprint(a, o[0], o[1]).intersection(footprint(b)).area <= 1e-6,
                                f"Wall junction blocks an opening: {a['id']} / {b['id']}")

    # ---- stairs and balconies ---------------------------------------------
    def stair(self, raw):
        fields(raw, ('id', 'from_level', 'to_level', 'start_m', 'heading_deg', 'width_m', 'material'),
               ('riser_m', 'tread_m'), 'stairwell')
        name = identifier(raw['id'])
        low, high = self.level(raw['from_level']), self.level(raw['to_level'])
        climb = high['z'] - low['z']
        require(climb > 0, 'A stair climbs from a lower level to a higher one')
        aim = number(raw.get('riser_m', 0.175), 0.14, 0.21, 'riser_m')
        count = max(1, round(climb / aim))
        riser = climb / count
        require(0.14 - 1e-9 <= riser <= 0.21 + 1e-9, f'No legal riser count for a {climb:.3f} m climb')
        tread = number(raw.get('tread_m', 0.28), 0.24, 0.34, 'tread_m')
        width = number(raw['width_m'], 0.6, 6.0, 'stair width_m')
        start = _point2(raw['start_m'], 'start_m')
        heading = math.radians(number(raw['heading_deg'], -360, 360, 'heading_deg'))
        d = (math.cos(heading), math.sin(heading))
        right = (d[1], -d[0])
        run = count * tread
        profile = [(0.0, low['z'])]
        for i in range(count):
            profile += [(i * tread, low['z'] + (i + 1) * riser), ((i + 1) * tread, low['z'] + (i + 1) * riser)]
        profile += [(run, high['z'] - riser), (tread, low['z'])]

        def world(s, z, w):
            off = w - width / 2
            return (start[0] + d[0] * s + right[0] * off, start[1] + d[1] * s + right[1] * off, z)

        solid = solids.extrude(profile, (), world, width, name)

        def plan(s0, s1):
            return [world(s, 0, w)[:2] for s, w in ((s0, 0), (s1, 0), (s1, width), (s0, width))]

        x0, y0, x1, y1 = self.bounds
        for x, y in plan(0.0, run):
            require(x0 - 1e-6 <= x <= x1 + 1e-6 and y0 - 1e-6 <= y <= y1 + 1e-6, 'Stair leaves bounds_m: ' + name)
        self.add(name, 'stair', solid, raw['material'], level=low['id'], walkable=True,
                 uv_origin=(start[0], start[1], low['z']), uv_yaw=math.degrees(heading),
                 riser_m=round(riser, 6), tread_m=tread, steps=count)
        # Open the slab above wherever a walker on the flight would otherwise lack headroom.
        limit = high['z'] - high['slab'] - HEADROOM
        first = next((i for i in range(count) if low['z'] + (i + 1) * riser > limit), count - 1)
        high['cutouts'].append(plan(first * tread, run))
        foot, head = world(-0.3, low['z'], width / 2), world(run + 0.3, high['z'], width / 2)
        self.links.append({'kind': 'stair', 'id': name, 'level_id': low['id'], 'to_level_id': high['id'],
                           'from_m': [round(v, 6) for v in foot], 'to_m': [round(v, 6) for v in head],
                           'width_m': width, 'length_m': round(math.hypot(run, climb), 6)})

    def balcony(self, raw):
        fields(raw, ('id', 'wall_id', 'center_m', 'width_m', 'depth_m', 'side', 'slab_thickness_m',
                     'guard_height_m', 'material', 'guard_material'), label='balcony')
        name = identifier(raw['id'])
        wall = self.walls.get(raw['wall_id'])
        require(wall is not None, 'Unknown balcony wall')
        require(raw['side'] in CARDINALS, 'Balcony side is left or right of its wall')
        sign = 1 if raw['side'] == 'left' else -1
        level = self.levels[wall['level']]
        width = number(raw['width_m'], 0.6, wall['length'], 'balcony width_m')
        centre = number(raw['center_m'], width / 2, wall['length'] - width / 2, 'balcony center_m')
        depth = number(raw['depth_m'], 0.4, 4.0, 'balcony depth_m')
        thick = number(raw['slab_thickness_m'], 0.05, 0.6, 'balcony slab_thickness_m')
        guard = number(raw['guard_height_m'], 0.9, 1.2, 'guard_height_m')
        s, u, n = wall['start'], wall['u'], wall['n']

        def at(x, out):
            off = sign * (wall['thickness'] / 2 + out)
            return (s[0] + u[0] * x + n[0] * off, s[1] + u[1] * x + n[1] * off)

        x0, x1 = centre - width / 2, centre + width / 2
        outline = [at(x0, 0), at(x1, 0), at(x1, depth), at(x0, depth)]
        if sign < 0:
            outline.reverse()
        self.add(name, 'balcony', solids.slab(outline, (), level['z'], thick, name), raw['material'],
                 level=level['id'], walkable=True)
        rail = 0.05
        edges = (((x0, rail / 2), (x0, depth - rail / 2)), ((x0, depth - rail / 2), (x1, depth - rail / 2)),
                 ((x1, depth - rail / 2), (x1, rail / 2)))
        for e, (a, b) in enumerate(edges):
            a, b = (a[0] + (rail / 2 if e == 0 else 0), a[1]), (b[0] - (rail / 2 if e == 2 else 0), b[1])
            if e == 1:
                a, b = (a[0] + rail / 2, a[1]), (b[0] - rail / 2, b[1])
            p, q = at(*a), at(*b)
            span = math.dist(p, q)
            yaw = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))
            mid = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
            self.add(f'{name}_rail_{e}', 'guard_rail',
                     solids.box((*mid, level['z'] + guard - rail / 2), (span + rail, rail, rail), yaw),
                     raw['guard_material'], level=level['id'])
            posts = max(1, math.ceil(span / 0.11))  # balusters: gaps stay below a child's head
            require(posts <= 200, 'Balcony too long for one balustrade')
            for i in range(posts + 1):
                f = i / posts
                xy = (p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f)
                if e and i == 0:  # corner post already placed by the previous edge
                    continue
                size = 0.02 if 0 < i < posts else rail
                self.add(f'{name}_post_{e}_{i}', 'guard_post',
                         solids.box((*xy, level['z'] + (guard - rail) / 2), (size, size, guard - rail), yaw),
                         raw['guard_material'], level=level['id'])

    # ---- slabs and zones --------------------------------------------------
    def zones(self):
        from shapely.geometry import Polygon
        zones = []
        for raw in _rows(self.spec.get('activity_zones', []), 64, 'activity zones'):
            fields(raw, ('id', 'level_id', 'polygon_xy_m', 'z_min_m', 'z_max_m'),
                   ('portals', 'acoustic_preset', 'dressing_tags', 'floor_material'), 'activity zone')
            name = identifier(raw['id'])
            require(all(z['id'] != name for z in zones), 'Duplicate activity zone')
            level = self.level(raw['level_id'])
            polygon = _polygon(raw['polygon_xy_m'], 'polygon_xy_m')
            shape = Polygon(polygon)
            require(Polygon(level['outline']).buffer(1e-6).contains(shape), f'Zone {name} leaves its level outline')
            for other in zones:
                if other['level_id'] == level['id']:
                    require(shape.intersection(Polygon(other['polygon_xy_m'])).area <= 1e-6,
                            f"Activity zones overlap: {name} / {other['id']}")
            z0 = number(raw['z_min_m'], -500, 1000, 'z_min_m')
            z1 = number(raw['z_max_m'], -500, 1031, 'z_max_m')
            require(z1 - z0 >= 0.5, f'Zone {name} needs a positive height')
            zones.append({'id': name, 'level_id': level['id'], 'polygon_xy_m': [list(p) for p in polygon],
                          'z_min_m': z0, 'z_max_m': z1,
                          'portals': [text(p, 'portal', 160) for p in _rows(raw.get('portals', []), 32, 'portals')],
                          'acoustic_preset': identifier(raw.get('acoustic_preset', 'neutral')),
                          'dressing_tags': [identifier(t) for t in _rows(raw.get('dressing_tags', []), 32, 'tags')],
                          **({'floor_material': self.material(raw['floor_material'])}
                             if 'floor_material' in raw else {})})
        portals = {f"{o['wall']}.{o['id']}" for o in self.openings if o['kind'] != 'window'}
        portals |= {link['id'] for link in self.links if link['kind'] == 'stair'}
        for zone in zones:
            for p in zone['portals']:
                require(p in portals, f"Zone {zone['id']}: unknown or non-traversable portal {p}")
        return zones

    def floors(self, zones):
        """One slab mesh per zone plus one remainder per level, with cutouts removed."""
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        for level in self.levels.values():
            own = [z for z in zones if z['level_id'] == level['id'] and 'floor_material' in z]
            pieces = [(f"floor_{level['id']}_{z['id']}", z['polygon_xy_m'], level['cutouts'], z['floor_material'],
                       z['id']) for z in own]
            rest = Polygon(level['outline'])
            if own:
                rest = rest.difference(unary_union([Polygon(z['polygon_xy_m']) for z in own]))
            if rest.area > 1e-4:
                holes = level['cutouts'] + [z['polygon_xy_m'] for z in own]
                pieces.append((f"floor_{level['id']}", level['outline'], holes, level['material'], None))
            for name, outline, holes, material, zone in pieces:
                solid = solids.slab(outline, holes, level['z'], level['slab'], name)
                self.add(name, 'floor', solid, material, level=level['id'], zone=zone, walkable=True)

    # ---- roof ---------------------------------------------------------------
    def roof(self, raw):
        fields(raw, ('kind', 'soffit_thickness_m', 'material'),
               ('pitch_deg', 'ridge_axis', 'eaves_overhang_m'), 'roof')
        kind = raw['kind']
        require(kind in ROOF_KINDS, 'Unknown roof kind')
        flat = kind == 'flat'
        require(flat == ('pitch_deg' not in raw), 'A pitched or curved roof needs pitch_deg; a flat roof has none')
        axial = kind in ('shed', 'gabled', 'curved_barrel')
        require(axial == ('ridge_axis' in raw), 'shed, gabled and barrel roofs need ridge_axis (x or y)')
        axis = raw.get('ridge_axis', 'x')
        require(axis in ('x', 'y'), 'ridge_axis is x or y')
        pitch = 0.0 if flat else number(raw['pitch_deg'], 1, 70, 'pitch_deg')
        over = number(raw.get('eaves_overhang_m', 0.0), 0.0, 3.0, 'eaves_overhang_m')
        thick = number(raw['soffit_thickness_m'], 0.02, 1.0, 'soffit_thickness_m')
        level = list(self.levels.values())[-1]
        eave = level['z'] + level['clear']
        walls = [w for w in self.walls.values() if w['level'] == level['id']]
        pts = []
        for w in walls:
            s, u, n, t = w['start'], w['u'], w['n'], w['thickness'] / 2
            pts += [(s[0] + u[0] * x + n[0] * d, s[1] + u[1] * x + n[1] * d)
                    for x in (0.0, w['length']) for d in (-t, t)]
        pts = pts or level['outline']
        # Footprint of the outer wall faces; wall centre lines do not include the corner thickness.
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
        ex0, ex1, ey0, ey1 = x0 - over, x1 + over, y0 - over, y1 + over
        t = math.tan(math.radians(pitch))
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        half = (y1 - y0) / 2 if axis == 'x' else (x1 - x0) / 2

        def across(x, y):
            return (y - my) if axis == 'x' else (x - mx)

        def underside(x, y):
            if kind == 'flat':
                return eave
            if kind == 'shed':
                return eave + t * (across(x, y) + half)
            if kind == 'gabled':
                return eave + t * (half - abs(across(x, y)))
            if kind == 'hipped':
                return eave + t * min(x - x0, x1 - x, y - y0, y1 - y)
            theta = math.radians(pitch)
            if kind == 'curved_barrel':
                radius, d2 = half / math.sin(theta), across(x, y) ** 2
            else:
                radius = math.hypot(x1 - x0, y1 - y0) / 2 / math.sin(theta)
                d2 = (x - mx) ** 2 + (y - my) ** 2
            require(d2 <= radius * radius + 1e-9, 'Roof overhang passes beyond the curve: lower pitch or overhang')
            return eave + math.sqrt(max(0.0, radius * radius - d2)) - radius * math.cos(theta)

        def lift(x, y):
            return (x, y, underside(x, y))

        def quad(a, b, c, d):
            return [[a, b, c], [a, c, d]]

        surface = []
        if kind == 'hipped':
            lx, ly = ex1 - ex0, ey1 - ey0
            if lx >= ly:
                r1, r2 = lift(ex0 + ly / 2, my), lift(ex1 - ly / 2, my)
                c00, c10, c11, c01 = lift(ex0, ey0), lift(ex1, ey0), lift(ex1, ey1), lift(ex0, ey1)
                surface = quad(c00, c10, r2, r1) + [[c10, c11, r2]] + quad(c11, c01, r1, r2) + [[c01, c00, r1]]
            else:
                r1, r2 = lift(mx, ey0 + lx / 2), lift(mx, ey1 - lx / 2)
                c00, c10, c11, c01 = lift(ex0, ey0), lift(ex1, ey0), lift(ex1, ey1), lift(ex0, ey1)
                surface = [[c00, c10, r1]] + quad(c10, c11, r2, r1) + [[c11, c01, r2]] + quad(c01, c00, r1, r2)
        else:
            def cuts(lo, hi, curved, mid):
                if curved:
                    return [lo + (hi - lo) * i / 24 for i in range(25)]
                return sorted({lo, hi, mid} if mid is not None else {lo, hi})

            dome = kind == 'curved_dome'
            barrel = kind == 'curved_barrel'
            gable = kind == 'gabled'
            xs = cuts(ex0, ex1, dome or (barrel and axis == 'y'), mx if gable and axis == 'y' else None)
            ys = cuts(ey0, ey1, dome or (barrel and axis == 'x'), my if gable and axis == 'x' else None)
            for a, b in zip(xs, xs[1:]):
                for c, d in zip(ys, ys[1:]):
                    surface += quad(lift(a, c), lift(b, c), lift(b, d), lift(a, d))
        solid = solids.thicken(surface, thick, 'roof')
        self.add('roof', 'roof', solid, raw['material'], level=level['id'], uv_origin=(x0, y0, eave))
        if flat:
            return
        # Tympana: close the gap between the wall tops and a raised underside along each edge.
        depth = max((w['thickness'] for w in walls), default=0.2)
        edges = (('s', (x0, y0), (x1, y0), (0, 1)), ('e', (x1, y0), (x1, y1), (-1, 0)),
                 ('n', (x1, y1), (x0, y1), (0, -1)), ('w', (x0, y1), (x0, y0), (1, 0)))
        for tag, a, b, inward in edges:
            span = math.dist(a, b)
            d = ((b[0] - a[0]) / span, (b[1] - a[1]) / span)
            stations = sorted({span * i / 24 for i in range(25)} | {span / 2})
            line = [(s, underside(a[0] + d[0] * s, a[1] + d[1] * s)) for s in stations]
            if max(z for _, z in line) - eave <= 1e-4:
                continue
            profile = [(0.0, eave), (span, eave)]
            profile += [(s, z) for s, z in reversed(line) if z - eave > 1e-6]
            profile = [p for i, p in enumerate(profile) if p != profile[i - 1]]

            def world(s, z, w, a=a, d=d):
                # (along, up, w) is right-handed when w points out of the building.
                out = (d[1], -d[0])
                off = w - depth
                return (a[0] + d[0] * s + out[0] * off, a[1] + d[1] * s + out[1] * off, z)

            name = 'roof_infill_' + tag
            solid = solids.extrude(profile, (), world, depth, name)
            material = walls[0]['material'] if walls else raw['material']
            self.add(name, 'tympanum', solid, material, level=level['id'], uv_origin=(a[0], a[1], eave),
                     uv_yaw=math.degrees(math.atan2(d[1], d[0])))

    # ---- bays, lights, forms ----------------------------------------------
    def kit_bays(self):
        bays = []
        for raw in _rows(self.spec.get('kit_bays', []), 512, 'kit bays'):
            fields(raw, ('id', 'kit_asset_id', 'socket_a', 'socket_b', 'span_m', 'level_id', 'transform_4x4'),
                   label='kit bay')
            name = identifier(raw['id'])
            require(all(b['id'] != name for b in bays), 'Duplicate kit bay')
            self.level(raw['level_id'])
            kit = identifier(raw['kit_asset_id'])
            require(kit in self.kits, f'Kit bay {name}: unknown kit asset {kit}')
            pitch = number(self.kits[kit]['grid_pitch_m'], 0.05, 50, 'grid_pitch_m')
            span = number(raw['span_m'], 0.05, 200, 'span_m')
            count = max(1, round(span / pitch))
            stretch = span / (count * pitch)
            require(1 / 1.15 - 1e-9 <= stretch <= 1.15 + 1e-9,
                    f'Kit bay {name}: {span} m is not a whole number of {pitch} m bays within 1.15x trim stretch')
            m = raw['transform_4x4']
            require(isinstance(m, list) and len(m) == 4, 'transform_4x4 needs four rows')
            m = [vector(r, 4, -SPAN, SPAN, 'transform_4x4') for r in m]
            require(m[3] == [0, 0, 0, 1], 'transform_4x4 must be affine')
            cols = [[m[r][c] for r in range(3)] for c in range(3)]
            for i in range(3):
                for j in range(3):
                    dot = sum(a * b for a, b in zip(cols[i], cols[j]))
                    require(abs(dot - (i == j)) < 1e-5, 'transform_4x4 must be rigid (rotation and translation only)')
            a, b, c = cols
            det = (a[0] * (b[1] * c[2] - b[2] * c[1]) - b[0] * (a[1] * c[2] - a[2] * c[1])
                   + c[0] * (a[1] * b[2] - a[2] * b[1]))
            require(det > 0, 'transform_4x4 must not mirror')
            bays.append({'id': name, 'kit_asset_id': kit, 'socket_a': identifier(raw['socket_a']),
                         'socket_b': identifier(raw['socket_b']), 'span_m': span, 'level_id': raw['level_id'],
                         'bays': count, 'stretch': round(stretch, 6), 'transform_4x4': m})
        return bays

    def lights(self, zones):
        lights, zone_ids = [], {z['id'] for z in zones}
        for raw in _rows(self.spec.get('lights', []), 256, 'lights'):
            fields(raw, ('id', 'kind', 'position_m', 'power_w_or_irr', 'kelvin_or_rgb'),
                   ('target_m', 'size_m', 'spot_deg', 'blend', 'ies_path', 'zone_id'), 'light')
            name = identifier(raw['id'])
            require(name not in self.ids and all(v['id'] != name for v in lights), 'Duplicate light id')
            kind = raw['kind']
            require(kind in LIGHT_KINDS, 'Unknown light kind')
            require(kind == 'POINT' or 'target_m' in raw, f'{kind} light needs target_m')
            require(('spot_deg' in raw) == (kind == 'SPOT'), 'spot_deg belongs to SPOT lights')
            require('blend' not in raw or kind == 'SPOT', 'blend belongs to SPOT lights')
            require('ies_path' not in raw or kind in ('POINT', 'SPOT'), 'IES profiles need a POINT or SPOT light')
            light = {'id': name, 'kind': kind, 'position_m': _point3(raw['position_m'], 'position_m'),
                     'power_w_or_irr': number(raw['power_w_or_irr'], 0, 1e7, 'power_w_or_irr')}
            colour = raw['kelvin_or_rgb']
            light['kelvin_or_rgb'] = (vector(colour, 3, 0, 1, 'light rgb') if isinstance(colour, list)
                                      else number(colour, 1000, 20000, 'light kelvin'))
            if 'target_m' in raw:
                light['target_m'] = _point3(raw['target_m'], 'target_m')
                require(math.dist(light['target_m'], light['position_m']) > 1e-4, 'Light target equals position')
            light['size_m'] = number(raw.get('size_m', 0.1), 0.001, 100, 'size_m')
            if kind == 'SPOT':
                light['spot_deg'] = number(raw['spot_deg'], 1, 179, 'spot_deg')
                light['blend'] = number(raw.get('blend', 0.15), 0, 1, 'blend')
            if 'ies_path' in raw:
                light['ies_path'] = self._relative(raw['ies_path'], 'ies_path')
            if 'zone_id' in raw:
                require(raw['zone_id'] in zone_ids, 'Light references an unknown zone')
                light['zone_id'] = raw['zone_id']
            lights.append(light)
        return lights

    def measured_forms(self):
        for raw in _rows(self.spec.get('forms', []), 256, 'architectural forms'):
            form, proof = compile_form(raw)
            solid = {'vertices': [[round(float(v), solids.SNAP) + 0.0 for v in p] for p in form['vertices']],
                     'triangles': [list(t) for t in form['triangles']]}
            solids.check_closed(solid, form['id'])
            self.add(form['id'], 'form', solid, form['finish'], uvs=form.get('uvs'),
                     **({'attributes': form['attributes']} if 'attributes' in form else {}))
            self.forms.append(proof)

    # ---- entry --------------------------------------------------------------
    def build(self):
        self.read_levels()
        for raw in _rows(self.spec.get('walls', []), 256, 'walls'):
            self.wall(raw)
        self.junctions()
        for raw in _rows(self.spec.get('stairwells', []), 32, 'stairwells'):
            self.stair(raw)
        zones = self.zones()
        self.floors(zones)
        for raw in _rows(self.spec.get('balconies', []), 64, 'balconies'):
            self.balcony(raw)
        if 'roof' in self.spec:
            self.roof(self.spec['roof'])
        self.measured_forms()
        bays = self.kit_bays()
        lights = self.lights(zones)
        unused = sorted(set(self.materials) - self.used)
        require(not unused, 'Unused material entries: ' + ', '.join(unused))
        for o in self.openings:
            o['rect'] = [round(v, 6) for v in o['rect']]
            o['clear'] = [round(v, 6) for v in o.get('clear', o['rect'])]
        evidence = {'schema': SCHEMA, 'recipe_sha256': fingerprint(self.spec),
                    'geometry_sha256': fingerprint([[o['id'], o['vertices'], o['triangles']] for o in self.objects]),
                    'object_count': len(self.objects), 'triangles': self.triangles, 'rendered_review': False}
        if self.forms:
            evidence['forms'] = self.forms
        return {'schema': SCHEMA, 'name': self.name, 'units': 'metres', 'up': 'Z', 'bounds_m': list(self.bounds),
                'levels': [{'id': v['id'], 'z_base_m': v['z'], 'clear_height_m': v['clear'],
                            'slab_thickness_m': v['slab'], 'outline_m': [list(p) for p in v['outline']]}
                           for v in self.levels.values()],
                'materials': self.materials, 'objects': self.objects, 'openings': self.openings,
                'links': self.links, 'zones': zones, 'kit_bays': bays, 'lights': lights, 'evidence': evidence}


def compile_shell(spec, kits=None):
    """Compile a world-shell/v2 spec. ``kits`` maps kit asset ids to their ``kit-asset/v1`` records."""
    return _Shell(copy.deepcopy(spec), kits).build()


def validate(record, kits=None):
    """Recompile a stored ``{'recipe':..., 'evidence':...}`` record and require identical evidence."""
    fields(record, ('recipe', 'evidence'), label='shell record')
    fresh = compile_shell(record['recipe'], kits)
    require(fresh['evidence'] == record['evidence'], 'Shell publication differs from its recipe')
    return fresh


def record(spec, kits=None):
    """The replayable record stored beside a published shell."""
    return {'recipe': copy.deepcopy(spec), 'evidence': compile_shell(spec, kits)['evidence']}


def inspect(path, kits=None, *, assembly_path=None):
    """Replay-check a shell record, a ``world_assembly.json``, or a registered world name."""
    if assembly_path is not None:
        target = Path(assembly_path)
    else:
        target = Path(path)
        if not target.exists():
            from production_engine import world_library
            resolved = world_library.resolve_world(str(path))
            require(resolved is not None, f'Unknown world or missing shell record: {path}')
            return {'name': resolved.manifest.get('world_id', str(path)),
                    'world_id': resolved.manifest.get('world_id'),
                    'schema': resolved.manifest.get('schema'),
                    'manifest_sha256': hashlib.sha256(resolved.manifest_path.read_bytes()).hexdigest(),
                    'paths': {k: str(v) for k, v in sorted(resolved.paths.items())},
                    'zones': list(resolved.manifest.get('zones', []))}
    stored = json.loads(target.read_text(encoding='utf-8'))
    if stored.get('schema') == 'world-assembly/v1' or ('world_id' in stored and 'layers' in stored and 'recipe' not in stored):
        return {'name': stored.get('world_id', target.stem),
                'world_id': stored.get('world_id'),
                'schema': stored.get('schema'),
                'manifest_sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
                'zones': list(stored.get('zones', []))}
    shell = validate(stored, kits)
    return {'name': shell['name'], 'evidence': shell['evidence'],
            'record_sha256': hashlib.sha256(target.read_bytes()).hexdigest()}
