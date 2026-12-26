"""Declarative recipe features: modifier stacks, UV projection, lights and budgets.

Validation and UV math are pure Python so recipes fail before Blender starts.
Only apply_modifiers() and light() touch bpy.
"""
import math

from .contracts import fields, num, require, vec

PROJECTIONS = ('box', 'planar', 'cylindrical', 'spherical')
# Mirrors director_engine.creative.subject_graph.GEOMETRY_ROLES.
GEOMETRY_ROLES = ('organic_skin', 'deforming_hero', 'rigid_prop', 'hair', 'garment', 'hardware', 'volume', 'card')

RUNGS = ('S0', 'S1', 'S2', 'S3', 'S4', 'S5')
LIGHT_TYPES = ('AREA', 'POINT', 'SUN', 'SPOT')
MAX_COMPONENTS = 4096
_SCOPE_CAPS = {'prop': 1024, 'set': MAX_COMPONENTS, 'world': MAX_COMPONENTS}
MAX_MODIFIERS = 8
MAX_METABALLS = 512
MAX_METABALL_CELLS = 8_000_000  # bounds voxel work: (extent / resolution) ** 3
MAX_REMESH_FACES = 2_000_000

# Self-contained modifiers only: anything that needs a second object belongs in a custom builder.
_MODIFIER_FIELDS = {
    'bevel': (('width',), ('segments', 'angle')),
    'subsurf': (('levels',), ()),
    'solidify': (('thickness',), ('offset',)),
    'mirror': (('axes',), ()),
    'array': (('count', 'offset'), ()),
    'weighted_normal': ((), ()),
    'triangulate': ((), ()),
    'decimate': (('ratio',), ()),
    'remesh': (('voxel_size',), ()),
}


def component_cap(scene):
    scope = scene.get('scope', 'set')
    require(scope in _SCOPE_CAPS, f'Unknown scene scope {scope!r}; use prop, set or world')
    return _SCOPE_CAPS[scope]


def _integer(value, low, high, label):
    require(type(value) is int and low <= value <= high, f'{label} must be an integer in {low}..{high}')
    return value


def validate_modifiers(rows):
    require(isinstance(rows, list) and len(rows) <= MAX_MODIFIERS, f'modifiers: at most {MAX_MODIFIERS} entries')
    copies = 1
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get('type'), str) and row['type'] in _MODIFIER_FIELDS,
                f'Unknown modifier; choose one of {sorted(_MODIFIER_FIELDS)}')
        kind = row['type']
        required, optional = _MODIFIER_FIELDS[kind]
        fields(row, ('type', *required), optional, f'{kind} modifier')
        if kind == 'bevel':
            num(row['width'], .00001, 10)
            _integer(row.get('segments', 3), 1, 12, 'bevel segments')
            num(row.get('angle', 30), 1, 180)
        elif kind == 'subsurf':
            copies *= 4 ** _integer(row['levels'], 1, 4, 'subsurf levels')
        elif kind == 'solidify':
            num(row['thickness'], -10, 10)
            require(row['thickness'] != 0, 'solidify thickness must be nonzero')
            num(row.get('offset', -1), -1, 1)
            copies *= 2
        elif kind == 'mirror':
            axes = row['axes']
            require(isinstance(axes, list) and axes and all(a in ('x', 'y', 'z') for a in axes)
                    and len(set(axes)) == len(axes), 'mirror axes must be distinct x, y, z')
            copies *= 2 ** len(axes)
        elif kind == 'array':
            copies *= _integer(row['count'], 2, 256, 'array count')
            vec(row['offset'], 3, -1000, 1000)
        elif kind == 'decimate':
            num(row['ratio'], .001, 1)
        elif kind == 'remesh':
            num(row['voxel_size'], .002, 10)
    require(copies <= 4096, 'Modifier stack would multiply geometry more than 4096 times')
    return rows


def validate_metaball(component):
    balls = component['balls']
    require(isinstance(balls, list) and 0 < len(balls) <= MAX_METABALLS, 'metaball needs 1..512 balls')
    low, high = [math.inf] * 3, [-math.inf] * 3
    positive = False
    for ball in balls:
        fields(ball, ('position', 'radius'), ('stiffness', 'negative'), 'metaball element')
        p = vec(ball['position'], 3, -1000, 1000)
        radius = num(ball['radius'], .001, 100)
        num(ball.get('stiffness', 2), .01, 10)
        require(type(ball.get('negative', False)) is bool, 'metaball negative must be boolean')
        positive |= not ball.get('negative', False)
        for axis in range(3):
            low[axis] = min(low[axis], p[axis] - radius)
            high[axis] = max(high[axis], p[axis] + radius)
    require(positive, 'metaball needs at least one positive element')
    resolution = num(component.get('resolution', .05), .002, 10)
    num(component.get('threshold', .6), .01, 5)
    cells = math.prod((high[a] - low[a]) / resolution + 1 for a in range(3))
    require(cells <= MAX_METABALL_CELLS, 'metaball resolution is too fine for its extent')


def validate_curve(component):
    points, radii = component['points'], component['radii']
    require(isinstance(points, list) and 2 <= len(points) <= 2048, 'curve needs 2..2048 points')
    [vec(p) for p in points]
    require(isinstance(radii, list) and len(radii) == len(points), 'curve needs one radius per point')
    [num(r, 0, 100) for r in radii]
    require(max(radii) > 0, 'curve needs a positive radius')
    require(all(math.dist(a, b) > 1e-6 for a, b in zip(points, points[1:])), 'curve has coincident points')
    _integer(component.get('bevel_resolution', 6), 0, 16, 'curve bevel_resolution')


def validate_uvs(uvs, count, label):
    require(isinstance(uvs, list) and len(uvs) == count, f'{label}: expected {count} UV pairs')
    [vec(uv, 2, -1000, 1000) for uv in uvs]


def validate_light(light_row):
    kind = light_row.get('type', 'AREA')
    require(kind in LIGHT_TYPES, f'Unknown light type {kind!r}')
    extra = {'AREA': ('size',), 'POINT': ('radius',), 'SUN': ('angle',),
             'SPOT': ('radius', 'spot_size', 'spot_blend')}[kind]
    required = ('id', 'position', 'target', 'energy', 'color') + (('size',) if kind == 'AREA' else ())
    fields(light_row, required, ('type',) + tuple(x for x in extra if x != 'size'), f'{kind} light')
    vec(light_row['position'])
    vec(light_row['target'])
    require(math.dist(light_row['position'], light_row['target']) > .001, 'Light target coincides')
    num(light_row['energy'], 0, 1e6)
    vec(light_row['color'], 3, 0, 1)
    if 'size' in light_row:
        num(light_row['size'], .01, 1000)
    num(light_row.get('radius', 0), 0, 100)
    num(light_row.get('angle', .526), 0, 180)
    num(light_row.get('spot_size', 45), 1, 180)
    num(light_row.get('spot_blend', .15), 0, 1)


def remesh_face_estimate(dimensions, voxel_size):
    """Upper estimate of voxel-remesh output: the bounding-box area measured in voxels."""
    x, y, z = dimensions
    return math.ceil(2 * (x * y + y * z + x * z) / (voxel_size * voxel_size))


def _newell(points):
    """Unnormalised face normal; robust for concave and non-planar faces."""
    normal = [0.0, 0.0, 0.0]
    for p, q in zip(points, points[1:] + points[:1]):
        normal[0] += (p[1] - q[1]) * (p[2] + q[2])
        normal[1] += (p[2] - q[2]) * (p[0] + q[0])
        normal[2] += (p[0] - q[0]) * (p[1] + q[1])
    return normal


def project_uvs(vertices, faces, mode, scale=1.0):
    """One UV pair per face corner, in face order. `scale` is metres per texture tile (box only)."""
    require(mode in PROJECTIONS, f'Unknown UV projection {mode!r}')
    low = [min(v[a] for v in vertices) for a in range(3)]
    span = [max(max(v[a] for v in vertices) - low[a], 1e-9) for a in range(3)]
    center = [low[a] + span[a] / 2 for a in range(3)]
    out = []
    for face in faces:
        points = [vertices[i] for i in face]
        if mode == 'cylindrical':
            normal = _newell(points)
            length = math.sqrt(sum(n * n for n in normal))
            if length and abs(normal[2]) > .99 * length:
                # A cap has no height to unwrap, so it gets a disc-shaped planar chart instead.
                flip = 1 if normal[2] > 0 else -1
                out.extend([.5 + flip * (p[0] - center[0]) / span[0], .5 + (p[1] - center[1]) / span[1]]
                           for p in points)
                continue
        if mode == 'box':
            normal = _newell(points)
            axis = max(range(3), key=lambda a: abs(normal[a]))
            u, v = {0: (1, 2), 1: (0, 2), 2: (0, 1)}[axis]
            # Flip U on back-facing sides so lettering never reads mirrored.
            flip = -1 if (normal[axis] < 0) != (axis == 1) else 1
            out.extend([flip * p[u] / scale, p[v] / scale] for p in points)
        elif mode == 'planar':
            # The two widest axes, so a flat part in any plane still gets area.
            u, v = sorted(sorted(range(3), key=lambda a: -span[a])[:2])
            out.extend([(p[u] - low[u]) / span[u], (p[v] - low[v]) / span[v]] for p in points)
        else:
            us, vs = [], []
            for p in points:
                x, y, z = (p[a] - center[a] for a in range(3))
                on_axis = math.hypot(x, y) < 1e-9
                us.append(None if on_axis else math.atan2(y, x) / math.tau + .5)
                if mode == 'cylindrical':
                    vs.append((p[2] - low[2]) / span[2])
                else:
                    radius = math.sqrt(x * x + y * y + z * z) or 1.0
                    vs.append(math.acos(max(-1.0, min(1.0, -z / radius))) / math.pi)
            known = [u for u in us if u is not None]
            if known and max(known) - min(known) > .5:  # face crosses the seam
                us = [u if u is None or u >= .5 else u + 1 for u in us]
                known = [u for u in us if u is not None]
            pole = sum(known) / len(known) if known else .5
            out.extend([pole if u is None else u, v] for u, v in zip(us, vs))
    return out


def loop_values(values, loop_vertex_indices, vertex_count, *, per_corner=False):
    """One value per loop. The caller names the domain: counts alone cannot tell them apart."""
    if per_corner:
        loops = len(loop_vertex_indices)
        require(len(values) == loops, f'Expected {loops} corner values, got {len(values)}')
        return list(values)
    require(len(values) == vertex_count, f'Expected {vertex_count} vertex values, got {len(values)}')
    return [values[i] for i in loop_vertex_indices]


# ---------------------------------------------------------------- Blender

def apply_modifiers(obj, rows):
    """Add a validated non-destructive stack; evaluated geometry is what gets audited."""
    copies = 1
    for index, row in enumerate(rows):
        kind = row['type']
        if kind == 'array':
            copies *= row['count']
        elif kind == 'mirror':
            copies *= 2 ** len(row['axes'])
        m = obj.modifiers.new(f'{index:02d}_{kind}', {'subsurf': 'SUBSURF'}.get(kind, kind.upper()))
        if kind == 'bevel':
            m.width, m.segments = row['width'], row.get('segments', 3)
            m.limit_method = 'ANGLE'
            m.angle_limit = math.radians(row.get('angle', 30))
            m.use_clamp_overlap = True
        elif kind == 'subsurf':
            m.levels = m.render_levels = row['levels']
        elif kind == 'solidify':
            m.thickness, m.offset = row['thickness'], row.get('offset', -1)
            m.use_even_offset = True
        elif kind == 'mirror':
            m.use_axis = [a in row['axes'] for a in ('x', 'y', 'z')]
        elif kind == 'array':
            m.count = row['count']
            m.use_relative_offset = False
            m.use_constant_offset = True
            m.constant_offset_displace = row['offset']
        elif kind == 'weighted_normal':
            m.keep_sharp = True
        elif kind == 'decimate':
            m.ratio = row['ratio']
        elif kind == 'remesh':
            # Measured from the mesh itself: Object.dimensions can lag behind a fresh edit.
            dimensions = [(max(v.co[a] for v in obj.data.vertices) - min(v.co[a] for v in obj.data.vertices))
                          * abs(obj.scale[a]) for a in range(3)]
            estimate = remesh_face_estimate(dimensions, row['voxel_size']) * copies
            require(estimate <= MAX_REMESH_FACES,
                    f'{obj.name}: voxel_size {row["voxel_size"]} would remesh to about {estimate} faces')
            m.mode, m.voxel_size = 'VOXEL', row['voxel_size']


def light(name, row):
    """Create the Blender light datablock for a validated recipe row."""
    import bpy
    kind = row.get('type', 'AREA')
    data = bpy.data.lights.new(name, kind)
    data.energy, data.color = row['energy'], row['color']
    if kind == 'AREA':
        data.size = row['size']
    elif kind == 'SUN':
        data.angle = math.radians(row.get('angle', .526))
    else:
        data.shadow_soft_size = row.get('radius', 0)
        if kind == 'SPOT':
            data.spot_size = math.radians(row.get('spot_size', 45))
            data.spot_blend = row.get('spot_blend', .15)
    return data
