"""Gate checks that compare the .blend with the brief and SubjectGraph, and judge retopo and fit.

Object arguments are Blender objects; importing this module never requires Blender.
"""
import math

PRIMARY_ROLES = ('organic_skin', 'deforming_hero')
TOPOLOGY_ROLES = PRIMARY_ROLES + ('garment',)
WARDROBE_ROLES = ('garment', 'hair')
HEIGHT_TOLERANCE = 0.15
QUAD_SHARE = 0.9
# Per role: how deep a vertex may sit inside the body (m), and what share may sit deeper.
# Hair roots are expected to be embedded in the scalp.
FIT_LIMITS = {'garment': (0.002, 0.02), 'hair': (0.01, 0.10)}
FIT_MAX_GAP = 0.03


def part_of(obj):
    """The SubjectGraph part an object belongs to: `studio_part_id`, else its name."""
    return str(obj.get('studio_part_id') or obj.name)


def object_roles(objects, parts):
    return {o.name: parts[part_of(o)] for o in objects if part_of(o) in parts}


def coverage_errors(rung, parts, objects, height_m, brief_height_m):
    """Without this, role-aware rules silently skip everything the graph does not name.

    S1 blocks out the primary parts; from S2 every non-volume part must exist and
    every visible object must belong to a part. Height holds at every blockout on.
    """
    errors = []
    present = {part_of(o) for o in objects}
    solid = {name for name, role in parts.items() if role != 'volume'}
    primary = {name for name in solid if parts[name] in PRIMARY_ROLES} or solid
    missing = sorted((primary if rung == 'S1' else solid) - present)
    if missing:
        errors.append('MISSING_PART: the SubjectGraph names parts with no visible object: ' + ', '.join(missing))
    if rung != 'S1':
        unmapped = sorted(o.name for o in objects if part_of(o) not in parts)
        if unmapped:
            errors.append('UNMAPPED_GEOMETRY: objects belong to no SubjectGraph part (name them after a part or '
                          'set studio_part_id): ' + ', '.join(unmapped))
    if not math.isclose(height_m, brief_height_m, rel_tol=HEIGHT_TOLERANCE):
        errors.append(f'METRIC_SCALE: the asset is {height_m:.3f} m tall but the brief says {brief_height_m:.3f} m')
    return errors


def topology_report(objects, roles):
    """Deforming surfaces must be quad retopology with marked seams."""
    rows, failures = {}, []
    for obj in objects:
        if roles.get(obj.name) not in TOPOLOGY_ROLES:
            continue
        if obj.type != 'MESH':
            failures.append(f'{obj.name}: a deforming surface must be a retopologised mesh, not {obj.type}')
            continue
        mesh = obj.data
        sizes = [p.loop_total for p in mesh.polygons]
        row = {'faces': len(sizes), 'quad_share': sum(n == 4 for n in sizes) / max(len(sizes), 1),
               'ngons': sum(n > 4 for n in sizes), 'seam_edges': sum(e.use_seam for e in mesh.edges)}
        rows[obj.name] = row
        if not sizes or row['quad_share'] < QUAD_SHARE:
            failures.append(f"{obj.name}: {row['quad_share']:.0%} quads; retopology needs {QUAD_SHARE:.0%}")
        if row['ngons']:
            failures.append(f"{obj.name}: {row['ngons']} n-gons")
        if not row['seam_edges']:
            failures.append(f'{obj.name}: no seam edges are marked')
    return {'passed': not failures, 'failures': failures, 'objects': rows}


def _world(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        matrix = evaluated.matrix_world
        points = [matrix @ v.co for v in mesh.vertices]
        faces = [tuple(p.vertices) for p in mesh.polygons]
        # A mirrored transform turns outward face windings inward.
        if matrix.determinant() < 0:
            faces = [f[::-1] for f in faces]
        return points, faces
    finally:
        evaluated.to_mesh_clear()


def fit_report(bpy, objects, roles):
    """Hair and wardrobe must touch the body without sinking into it."""
    from mathutils.bvhtree import BVHTree
    depsgraph = bpy.context.evaluated_depsgraph_get()
    wardrobe = [o for o in objects if roles.get(o.name) in WARDROBE_ROLES]
    points, faces = [], []
    for obj in objects:
        if roles.get(obj.name) in PRIMARY_ROLES:
            co, polygons = _world(obj, depsgraph)
            faces += [tuple(i + len(points) for i in f) for f in polygons]
            points += co
    failures, rows = [], {}
    if wardrobe and not faces:
        failures.append('hair and garments need an organic_skin or deforming_hero body to fit')
    elif wardrobe:
        body = BVHTree.FromPolygons(points, faces)
        for obj in wardrobe:
            co, _ = _world(obj, depsgraph)
            if not co:
                failures.append(f'{obj.name}: no vertices to fit')
                continue
            depth_limit, share_limit = FIT_LIMITS[roles[obj.name]]
            deep, gap = 0, math.inf
            for p in co:
                hit, normal, _, distance = body.find_nearest(p)
                gap = min(gap, distance)
                deep += (p - hit).dot(normal) < -depth_limit
            row = {'sunk_share': deep / len(co), 'closest_gap_m': gap}
            rows[obj.name] = row
            if row['sunk_share'] > share_limit:
                failures.append(f"{obj.name}: {row['sunk_share']:.0%} of vertices are inside the body")
            if gap > FIT_MAX_GAP:
                failures.append(f'{obj.name}: floats {gap:.3f} m away from the body')
    return {'passed': not failures, 'failures': failures, 'objects': rows,
            'scope': 'nearest-surface test of wardrobe vertices against the body surfaces'}
