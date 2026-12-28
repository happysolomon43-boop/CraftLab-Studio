"""Sew, drape, verify and cache ``studio-garment-pattern/v1`` garments (P06.3).

Panels are meshed on their real outlines, sewn partners get matching vertex
counts so seams weld one to one, and ``pin_edges`` hang the garment from the
actor root. Every exported frame is measured: a garment that falls off the body,
keeps a seam open or lets the body through fails instead of being cached.

The mesh builder is pure Python; ``bake`` runs inside Blender.

    blender --background --python rigging_engine/pattern_drape.py -- --job job.json
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import tempfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rigging_engine.native_garment import DEFAULT_CACHE_BUDGET_VFRAMES, _euler_xyz_rotate, validate_pattern
from visual_asset_engine.modeling.sculpt_pipeline.foundation import need

SEWN = ('sewn', 'zipper', 'button_placket')
MAX_PANEL_VERTS = 6000
MAX_SAG_M = 0.25            # how far the garment's centre may drift from where it was cut, relative to the body
MAX_SEAM_GAP_M = 0.02       # widest sewing gap the weld may close
MAX_CORRECTION_M = 0.01     # deepest body penetration that is pushed out instead of failing


# ---------------------------------------------------------------- panel meshing

def _inside(x, y, poly):
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _segment_distance(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / ((dx * dx + dy * dy) or 1.0)))
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def _delaunay(points):
    """Bowyer-Watson triangulation; a deterministic sub-micrometre jitter breaks grid co-circularity."""
    pts = [(x + 1e-7 * math.sin(i * 12.9898), y + 1e-7 * math.sin(i * 78.233)) for i, (x, y) in enumerate(points)]
    n = len(pts)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-3) * 30
    pts += [(mx - span, my - span), (mx + span, my - span), (mx, my + span)]

    def circle(tri):
        (ax, ay), (bx, by), (cx, cy) = (pts[i] for i in tri)
        bx, by, cx, cy = bx - ax, by - ay, cx - ax, cy - ay
        d = 2 * (bx * cy - by * cx) or 1e-30
        ux = (cy * (bx * bx + by * by) - by * (cx * cx + cy * cy)) / d
        uy = (bx * (cx * cx + cy * cy) - cx * (bx * bx + by * by)) / d
        return ux + ax, uy + ay, ux * ux + uy * uy

    order = sorted(range(n), key=lambda i: pts[i])
    open_, done = [((n, n + 1, n + 2), circle((n, n + 1, n + 2)))], []
    for i in order:
        x, y = pts[i]
        edges, keep = {}, []
        for tri, (ux, uy, r2) in open_:
            dx = x - ux
            if dx > 0 and dx * dx > r2:             # points arrive left to right: this circle is finished
                done.append(tri)
            elif dx * dx + (y - uy) ** 2 < r2:
                for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
                    key = (a, b) if a < b else (b, a)
                    edges[key] = edges.get(key, 0) + 1
            else:
                keep.append((tri, (ux, uy, r2)))
        open_ = keep + [((a, b, i), circle((a, b, i))) for (a, b), count in edges.items() if count == 1]
    result = []
    for a, b, c in done + [t for t, _ in open_]:
        if max(a, b, c) >= n:
            continue
        (ax, ay), (bx, by), (cx, cy) = points[a], points[b], points[c]
        area = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
        if abs(area) > 1e-10:
            result.append((a, b, c) if area > 0 else (a, c, b))
    return result


def _edge(panel, pair):
    """``[i, j]`` as (outline edge index, reversed). The two corners must be neighbours."""
    count = len(panel['outline_2d_m'])
    i, j = pair
    if j == (i + 1) % count:
        return i, False
    need(i == (j + 1) % count, f"{panel['panel_id']}: edge {list(pair)} does not join neighbouring outline corners")
    return j, True


def _shaping(panel, px, py):
    """Out-of-plane fold from darts and pleats at a pattern point."""
    z = 0.0
    for dart in panel.get('darts', ()):
        dx, dy = px - dart['apex'][0], py - dart['apex'][1]
        half = dart['width_m'] / 2
        if abs(dy) <= dart['depth_m'] and abs(dx) < half:
            z += (1 - abs(dx) / half) * abs(dy) / dart['depth_m'] * dart['width_m'] * 0.35
    for pleat in panel.get('pleats', ()):
        distance = _segment_distance(px, py, pleat['start'], pleat['end'])
        width = pleat['depth_m']
        if distance < width:
            z += ((width - distance) if pleat['fold'] == 'knife'
                  else 0.5 * (1 + math.cos(math.pi * distance / width)) * width)
    return z


def build_panel_mesh_data(pattern):
    """3D panel geometry, ``UVPattern`` coordinates, sewing edges and pinned vertices."""
    validate_pattern(pattern)
    panels = {p['panel_id']: p for p in pattern['panels']}
    lengths = {(pid, k): math.dist(p['outline_2d_m'][k], p['outline_2d_m'][(k + 1) % len(p['outline_2d_m'])])
               for pid, p in panels.items() for k in range(len(p['outline_2d_m']))}
    counts = {key: max(1, math.ceil(length / panels[key[0]]['grid_spacing_m'])) for key, length in lengths.items()}
    seams = []
    for seam in pattern['seams']:
        a = (seam['panel_a'], *_edge(panels[seam['panel_a']], seam['edge_a']))
        b = (seam['panel_b'], *_edge(panels[seam['panel_b']], seam['edge_b']))
        if seam['kind'] in SEWN:
            seams.append((seam['seam_id'], a, b))
    for _ in range(len(seams) + 1):               # chains of seams settle on one shared count
        for _, a, b in seams:
            counts[a[:2]] = counts[b[:2]] = max(counts[a[:2]], counts[b[:2]])

    vertices, uvs, faces, chains, pinned = [], [], [], {}, []
    for pid, panel in panels.items():
        outline = [tuple(map(float, p)) for p in panel['outline_2d_m']]
        step = float(panel['grid_spacing_m'])
        points, local = [], {}
        for k, a in enumerate(outline):
            b = outline[(k + 1) % len(outline)]
            for s in range(counts[pid, k]):
                local[k, s] = len(points)
                t = s / counts[pid, k]
                points.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        boundary = len(points)
        x0, x1 = min(p[0] for p in outline), max(p[0] for p in outline)
        y0, y1 = min(p[1] for p in outline), max(p[1] for p in outline)
        nx, ny = max(1, round((x1 - x0) / step)), max(1, round((y1 - y0) / step))
        need(nx * ny <= MAX_PANEL_VERTS, f'{pid}: grid_spacing_m is too fine for this panel')
        for j in range(1, ny):
            for i in range(1, nx):
                x, y = x0 + (x1 - x0) * i / nx, y0 + (y1 - y0) * j / ny
                if _inside(x, y, outline) and min(_segment_distance(x, y, outline[k], outline[(k + 1) % len(outline)])
                                                  for k in range(len(outline))) > 0.5 * step:
                    points.append((x, y))
        tris = [t for t in _delaunay(points)
                if _inside(sum(points[i][0] for i in t) / 3, sum(points[i][1] for i in t) / 3, outline)]
        edges = {frozenset(e) for t in tris for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))}
        need(all(frozenset((i, (i + 1) % boundary)) in edges for i in range(boundary)) and
             len({i for t in tris for i in t}) == len(points),
             f'{pid}: outline could not be meshed; use a finer grid_spacing_m')

        base = len(vertices)
        for k in range(len(outline)):
            n = counts[pid, k]
            chains[pid, k] = [base + local[k, s] for s in range(n)] + [base + local[(k + 1) % len(outline), 0]]
        for pair in panel.get('pin_edges', ()):
            pinned += chains[pid, _edge(panel, pair)[0]]
        place, radius = panel['place_3d'], panel['place_3d']['wrap_radius_m']
        angle = math.radians(panel['grain_angle_deg'])
        for px, py in points:
            theta = (px - (x0 + x1) / 2) / radius
            # Local +Y points at the body: the panel curls round it. Folds stand away from it.
            local3 = [math.sin(theta) * radius, (1 - math.cos(theta)) * radius - _shaping(panel, px, py),
                      py - (y0 + y1) / 2]
            world = _euler_xyz_rotate(local3, place['rotation_euler'])
            vertices.append([w + p for w, p in zip(world, place['position'])])
            du, dv = (px - x0) / (x1 - x0) - 0.5, (py - y0) / (y1 - y0) - 0.5
            uvs.append([0.5 + du * math.cos(angle) - dv * math.sin(angle),
                        0.5 + du * math.sin(angle) + dv * math.cos(angle)])
        faces += [tuple(base + i for i in t) for t in tris]

    sewing = []
    for _, a, b in seams:
        first, second = chains[a[:2]], chains[b[:2]]
        cost = lambda other: sum(math.dist(vertices[i], vertices[j]) for i, j in zip(first, other))
        second = min((second, second[::-1]), key=cost)        # never sew a seam twisted
        sewing += [(i, j) for i, j in zip(first, second) if i != j]
    return {'garment_id': pattern['garment_id'], 'uv_pattern_layer': pattern.get('uv_pattern_layer', 'UVPattern'),
            'vertices': vertices, 'uv_pattern': uvs, 'faces': faces, 'sewing_edges': sewing,
            'pinned': sorted(set(pinned) - {i for pair in sewing for i in pair}), 'trims': list(pattern.get('trims', ())), 'cache': dict(pattern['cache'])}


def weld_map(count, sewing):
    """``(new index of each old vertex, old vertices behind each new one)``."""
    parent = list(range(count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in sewing:
        parent[root(a)] = root(b)
    index, groups, remap = {}, [], []
    for i in range(count):
        r = root(i)
        if r not in index:
            index[r] = len(groups)
            groups.append([])
        remap.append(index[r])
        groups[index[r]].append(i)
    return remap, groups


# ---------------------------------------------------------------- Blender bake

def _mesh_object(bpy, name, points, edges, faces, uv_name, uv_of_face):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(p) for p in points], edges, faces)
    mesh.update()
    layer = mesh.uv_layers.new(name=uv_name)
    for polygon, corners in zip(mesh.polygons, uv_of_face):
        for loop, uv in zip(polygon.loop_indices, corners):
            layer.data[loop].uv = uv
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _surface(bpy, obj):
    from mathutils.bvhtree import BVHTree
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        world = evaluated.matrix_world
        return BVHTree.FromPolygons([world @ v.co for v in mesh.vertices], [tuple(p.vertices) for p in mesh.polygons])
    finally:
        evaluated.to_mesh_clear()


def _depth(tree, point):
    """Distance a point sits inside a closed surface, or 0. Ray parity, majority of three."""
    from mathutils import Vector
    nearest, _, _, distance = tree.find_nearest(point)
    if nearest is None:
        return 0.0, None
    votes = 0
    for direction in ((1.0, 0.00013, 0.00029), (0.00017, 1.0, 0.00031), (0.00023, 0.00011, 1.0)):
        ray, origin, hits = Vector(direction).normalized(), point.copy(), 0
        for _ in range(64):
            hit = tree.ray_cast(origin, ray)[0]
            if hit is None:
                break
            hits += 1
            origin = hit + ray * 1e-5
        votes += hits % 2
    return (distance if votes >= 2 else 0.0), nearest


def bake(bpy, pattern, colliders, *, frame_start, frame_end, out_abc, fabric_thickness_m=None, preroll_frames=None,
         sewing_force_max=15.0, quality=8, self_distance_min=0.003, collider_thickness_outer=0.004,
         clearance_m=0.002, max_sag_m=MAX_SAG_M, budget_vframes=DEFAULT_CACHE_BUDGET_VFRAMES):
    """Drape on the colliders, verify every frame and bind an Alembic cache. Raises ValueError on any failure.

    ``colliders[0]`` is the actor root: pinned edges ride on it, so a walking
    actor carries the garment while the free cloth keeps its own inertia.
    """
    from mathutils import Matrix, Vector
    from production_engine.time_contracts import validate_rational_fps

    data = build_panel_mesh_data(pattern)
    need(colliders and all(c.type == 'MESH' for c in colliders), 'Drape needs at least one closed collider mesh')
    need(type(frame_start) is int and type(frame_end) is int and 1 <= frame_start < frame_end,
         'Drape needs a forward frame range starting at 1 or later')
    preroll = pattern['cache']['preroll_frames'] if preroll_frames is None else preroll_frames
    frames = list(range(frame_start, frame_end + 1))
    need(len(data['vertices']) * len(frames) <= budget_vframes, 'Garment cache exceeds its vertex-frame budget')
    rate = validate_rational_fps(pattern['cache']['fps_rational'])
    scene, root = bpy.context.scene, colliders[0]
    scene.render.fps, scene.render.fps_base = rate.num, float(rate.den)
    bpy.context.preferences.edit.use_negative_frames = True     # pre-roll may begin before frame 1
    start = frame_start - preroll
    scene.frame_set(frame_start)
    bpy.context.view_layer.update()
    rest_root = root.matrix_world.copy()

    uv_of_face = [[data['uv_pattern'][i] for i in face] for face in data['faces']]
    cloth_obj = _mesh_object(bpy, pattern['garment_id'] + '.sim', data['vertices'], data['sewing_edges'],
                             data['faces'], data['uv_pattern_layer'], uv_of_face)
    cloth_obj.parent = root
    cloth_obj.matrix_parent_inverse = rest_root.inverted()
    pins = cloth_obj.vertex_groups.new(name='StudioGarmentPins')
    if data['pinned']:
        pins.add(data['pinned'], 1.0, 'REPLACE')
    added = []
    for body in colliders:
        if not any(m.type == 'COLLISION' for m in body.modifiers):
            added.append((body, body.modifiers.new('StudioGarmentCollision', 'COLLISION')))
        body.collision.thickness_outer = collider_thickness_outer
    cloth = cloth_obj.modifiers.new('StudioGarmentCloth', 'CLOTH')
    s, c = cloth.settings, cloth.collision_settings
    s.quality, s.use_sewing_springs, s.sewing_force_max = quality, True, sewing_force_max
    s.vertex_group_mass = pins.name if data['pinned'] else ''
    c.use_collision, c.use_self_collision, c.self_distance_min = True, True, self_distance_min
    c.collision_quality = 4
    cloth.point_cache.frame_start, cloth.point_cache.frame_end = start, frame_end

    remap, groups = weld_map(len(data['vertices']), data['sewing_edges'])
    faces, face_uvs = [], []
    for face, corners in zip(data['faces'], uv_of_face):
        welded = [remap[i] for i in face]
        if len(set(welded)) == 3:
            faces.append(welded)
            face_uvs.append(corners)
    cut_centre = sum((Vector(v) for v in data['vertices']), Vector()) / len(data['vertices'])
    shots, worst = {}, {'sag_m': 0.0, 'seam_gap_m': 0.0, 'corrected_m': 0.0, 'corrected_vertices': 0}
    scene.frame_start, scene.frame_end = start, frame_end
    try:
        for frame in range(start, frame_end + 1):
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            evaluated = cloth_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            try:
                points = [evaluated.matrix_world @ v.co for v in mesh.vertices]
            finally:
                evaluated.to_mesh_clear()
            need(all(math.isfinite(x) for p in points for x in p), f'Cloth solve diverged at frame {frame}')
            if frame < frame_start:
                continue
            carried = root.matrix_world @ rest_root.inverted() @ cut_centre
            sag = (sum(points, Vector()) / len(points) - carried).length
            need(sag <= max_sag_m, f'Garment fell off the body: {sag:.2f} m adrift at frame {frame}; '
                                   'add pin_edges at the shoulders or waist, or fit the panels to the body')
            gap = max(((points[a] - points[b]).length for a, b in data['sewing_edges']), default=0.0)
            need(gap <= MAX_SEAM_GAP_M, f'Seam still open by {gap * 100:.1f} cm at frame {frame}; lengthen preroll_frames')
            welded = [sum((points[i] for i in group), Vector()) / len(group) for group in groups]
            trees = [_surface(bpy, body) for body in colliders]
            for tree in trees:
                for index, point in enumerate(welded):
                    depth, nearest = _depth(tree, point)
                    if depth <= 0.0:
                        continue
                    need(depth <= MAX_CORRECTION_M, f'Body passes {depth * 100:.1f} cm through the cloth at frame {frame}')
                    welded[index] = nearest + (nearest - point).normalized() * clearance_m
                    worst['corrected_vertices'] += 1
                    worst['corrected_m'] = max(worst['corrected_m'], depth)
            left = sum(_depth(tree, p)[0] > 0 for tree in trees for p in welded)
            need(left == 0, f'{left} garment vertices remain inside the body at frame {frame}')
            worst['sag_m'], worst['seam_gap_m'] = max(worst['sag_m'], sag), max(worst['seam_gap_m'], gap)
            shots[frame] = welded
    finally:
        for body, modifier in added:
            body.modifiers.remove(modifier)
        mesh = cloth_obj.data
        bpy.data.objects.remove(cloth_obj)
        bpy.data.meshes.remove(mesh)

    garment = _mesh_object(bpy, pattern['garment_id'], shots[frame_start], [], faces, data['uv_pattern_layer'], face_uvs)
    # Keys exist only long enough to feed the exporter; the delivered object plays the Alembic file.
    garment.shape_key_add(name='Basis')
    for frame in frames:
        key = garment.shape_key_add(name=f'f{frame}', from_mix=False)
        key.data.foreach_set('co', [x for p in shots[frame] for x in p])
        for at, value in ((frame - 1, 0.0), (frame, 1.0), (frame + 1, 0.0)):
            key.value = value
            key.keyframe_insert('value', frame=at)
    out = Path(out_abc)
    out.parent.mkdir(parents=True, exist_ok=True)
    scene.frame_start, scene.frame_end = frame_start, frame_end
    bpy.ops.object.select_all(action='DESELECT')
    garment.select_set(True)
    bpy.context.view_layer.objects.active = garment
    bpy.ops.wm.alembic_export(filepath=str(out), start=frame_start, end=frame_end, selected=True)
    garment.shape_key_clear()
    garment.animation_data_clear()
    garment.data.vertices.foreach_set('co', [x for p in shots[frame_start] for x in p])
    garment.data.update()

    before = set(bpy.data.cache_files)
    bpy.ops.cachefile.open(filepath=str(out))
    cache_file = (set(bpy.data.cache_files) - before).pop()
    modifier = garment.modifiers.new('StudioGarmentCache', 'MESH_SEQUENCE_CACHE')
    modifier.cache_file = cache_file
    scene.frame_set(frame_start)
    bpy.context.view_layer.update()
    paths = [p.path for p in cache_file.object_paths]
    need(paths, 'Alembic cache holds no mesh')
    modifier.object_path = max(paths, key=lambda p: p.count('/'))
    for frame in (frame_start, (frame_start + frame_end) // 2, frame_end):      # play it back before trusting it
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        evaluated = garment.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.to_mesh()
        try:
            drift = max((evaluated.matrix_world @ v.co - p).length for v, p in zip(mesh.vertices, shots[frame]))
        finally:
            evaluated.to_mesh_clear()
        need(drift <= 1e-3, f'Alembic playback differs from the solve by {drift:.4f} m at frame {frame}')
    scene.frame_set(frame_start)
    thickness = pattern.get('fabric_thickness_m', 0.002) if fabric_thickness_m is None else fabric_thickness_m
    solidify = garment.modifiers.new('StudioGarmentSolidify', 'SOLIDIFY')
    solidify.thickness, solidify.offset = thickness, 1.0         # grow outward, never into the body
    subsurf = garment.modifiers.new('StudioGarmentSubsurf', 'SUBSURF')
    subsurf.levels = subsurf.render_levels = 1
    return {'garment_id': pattern['garment_id'], 'object': garment.name, 'uv_pattern_layer': data['uv_pattern_layer'],
            'cache_format': 'abc', 'cache_path': str(out), 'modifier_type': 'MESH_SEQUENCE_CACHE',
            'fps_rational': rate.as_str(), 'preroll_frames': preroll, 'frame_range': [frame_start, frame_end + 1],
            'vertices': len(groups), 'vertex_frames': len(groups) * len(frames), 'welded_vertices':
            len(data['vertices']) - len(groups), 'penetration_passed': True, **{k: round(v, 5) for k, v in worst.items()}}


# ---------------------------------------------------------------- command line

def run_job(bpy, job_path):
    """Bake ``{pattern, source_blend, colliders, first, last, output}`` into a fresh folder, atomically."""
    job_path = Path(job_path).resolve()
    job = json.loads(job_path.read_text(encoding='utf-8'))
    need(isinstance(job, dict) and {'pattern', 'source_blend', 'colliders', 'first', 'last', 'output'} <= set(job)
         and set(job) <= {'pattern', 'source_blend', 'colliders', 'first', 'last', 'output', 'max_sag_m'},
         'Job needs pattern, source_blend, colliders, first, last and output')
    local = lambda value: (job_path.parent / value).resolve()
    output = local(job['output'])
    need(not output.exists(), 'Output already exists; choose a fresh folder')
    bpy.ops.wm.open_mainfile(filepath=str(local(job['source_blend'])), use_scripts=False)
    colliders = [bpy.data.objects.get(n) for n in job['colliders']]
    need(all(colliders), 'A named collider is not in the source file')
    pattern = job['pattern']
    if isinstance(pattern, str):
        pattern = json.loads(local(pattern).read_text(encoding='utf-8'))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.drape-', dir=output.parent) as temp:
        stage = Path(temp) / 'result'
        stage.mkdir()
        report = bake(bpy, pattern, colliders, frame_start=job['first'], frame_end=job['last'],
                      out_abc=stage / 'garment.abc', max_sag_m=job.get('max_sag_m', MAX_SAG_M))
        cache_file = bpy.data.objects[report['object']].modifiers['StudioGarmentCache'].cache_file
        cache_file.filepath = '//garment.abc'          # relative, so the folder can move
        bpy.ops.wm.save_as_mainfile(filepath=str(stage / 'garment.blend'), relative_remap=False)
        report['cache_path'] = 'garment.abc'
        (stage / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        os.rename(stage, output)
    return report


def main(argv=None):
    import argparse
    import bpy
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--job', required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if argv is None and '--' in sys.argv else argv)
    print('DRAPE ' + json.dumps(run_job(bpy, args.job)))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        print(f'DRAPE FAILED: {exc}', file=sys.stderr)
        sys.exit(1)
