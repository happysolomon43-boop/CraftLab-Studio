"""Seam UVs, atlas packing, the UV audit gate and Cycles cage baking (P05.4).

`audit_uv` is pure NumPy. Everything else needs Blender and imports it lazily.
"""
import math
from pathlib import Path

import numpy as np

from visual_asset_engine.construction.contracts import require

SEAM_ANGLE = {'hard_surface': 42.0, 'organic': 65.0}
MIN_FILL, MAX_OVERLAP, MAX_STRETCH_P95 = 0.65, 0.005, 1.5
MARGIN_PX = 16          # bake dilation
MAX_MISS = 0.05         # share of displacement texels whose rays may miss the high surface
AUDIT_RESOLUTION = 1024  # fill and overlap must not depend on the bake size
ISLAND_GAP_PX = 2       # packing margin around each island
MAPS = ('normal', 'ao', 'albedo', 'roughness', 'metallic', 'curvature', 'displacement')
_UV = 'StudioUV'


# --- audit -----------------------------------------------------------------

def _raster(tri, resolution):
    """Yield (xs, ys, barycentric) for texel centres strictly inside one UV triangle."""
    p = tri * resolution
    a, b, c = p
    d1, d2 = b - a, c - a
    area = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(area) < 1e-12:
        return None
    lo = np.clip(np.floor(p.min(0)).astype(int), 0, resolution)
    hi = np.clip(np.ceil(p.max(0)).astype(int), 0, resolution)
    if np.any(hi <= lo):
        return None
    gx, gy = np.meshgrid(np.arange(lo[0], hi[0]), np.arange(lo[1], hi[1]))
    dx, dy = gx + 0.5 - a[0], gy + 0.5 - a[1]
    b1 = (dx * d2[1] - dy * d2[0]) / area
    b2 = (d1[0] * dy - d1[1] * dx) / area
    b0 = 1 - b1 - b2
    # Half-open edge rule, offset off the grid, so shared edges count once.
    inside = (b0 > 1e-7) & (b1 > -1e-7) & (b2 > 1e-7)
    if not inside.any():
        return None
    return gx[inside], gy[inside], np.stack([b0[inside], b1[inside], b2[inside]], axis=1)


def audit_uv(uvs, positions, resolution=1024):
    """Fill, overlap and area stretch of (T,3,2) UVs over (T,3,3) triangles.

    A UDIM tile is the integer part of a triangle's UV centroid.
    """
    uvs, positions = np.asarray(uvs, float), np.asarray(positions, float)
    require(uvs.ndim == 3 and uvs.shape[1:] == (3, 2) and positions.shape == (len(uvs), 3, 3) and len(uvs) > 0,
            'Audit needs matching triangle UVs and positions')
    require(np.isfinite(uvs).all() and np.isfinite(positions).all(), 'Nonfinite UVs or positions')
    tiles = np.floor(uvs.mean(1)).astype(int)
    local = uvs - tiles[:, None, :]
    require((local > -1e-5).all() and (local < 1 + 1e-5).all(), 'A UV triangle crosses a tile boundary')
    covered = overlapped = 0
    used = sorted({tuple(t) for t in tiles})
    for tile in used:
        count = np.zeros((resolution, resolution), np.uint16)
        for i in np.flatnonzero((tiles == tile).all(1)):
            hit = _raster(local[i], resolution)
            if hit is not None:
                count[hit[1], hit[0]] += 1
        covered += int((count > 0).sum())
        overlapped += int((count > 1).sum())
    d1, d2 = uvs[:, 1] - uvs[:, 0], uvs[:, 2] - uvs[:, 0]
    flat = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) / 2
    surface = np.linalg.norm(np.cross(positions[:, 1] - positions[:, 0], positions[:, 2] - positions[:, 0]), axis=1) / 2
    real = surface > 1e-12
    require(real.any() and flat[real].sum() > 0, 'No mapped surface area')
    scale = flat[real].sum() / surface[real].sum()
    ratio = flat[real] / (surface[real] * scale)
    stretch = np.maximum(ratio, np.divide(1.0, ratio, out=np.full_like(ratio, 1e9), where=ratio > 1e-9))
    order = np.argsort(stretch)
    share = np.cumsum(surface[real][order]) / surface[real].sum()
    p95 = float(stretch[order][min(np.searchsorted(share, 0.95), len(order) - 1)])
    return {'fill': covered / (len(used) * resolution ** 2), 'overlap': overlapped / max(covered, 1),
            'area_stretch_p95': p95, 'tiles': [1001 + int(u) + 10 * int(v) for u, v in used]}


def gate(metrics, tier='HERO'):
    """Audit verdict. Only BACKGROUND assets may miss the thresholds."""
    failures = []
    if metrics['fill'] < MIN_FILL:
        failures.append(f"fill {metrics['fill']:.3f} < {MIN_FILL}")
    if metrics['overlap'] > MAX_OVERLAP:
        failures.append(f"overlap {metrics['overlap']:.4f} > {MAX_OVERLAP}")
    if metrics['area_stretch_p95'] > MAX_STRETCH_P95:
        failures.append(f"area stretch p95 {metrics['area_stretch_p95']:.2f} > {MAX_STRETCH_P95}")
    return {**metrics, 'tier': tier, 'failures': failures, 'passed': not failures or tier == 'BACKGROUND'}


def dilate(values, known, steps=MARGIN_PX):
    """Grow known texels outward so filtering at island borders never reads background."""
    values, known = np.array(values, np.float32), np.array(known, bool)
    height, width = values.shape
    for _ in range(steps):
        if known.all():
            break
        total = np.zeros_like(values)
        count = np.zeros_like(values)
        padded_v = np.pad(np.where(known, values, 0), 1)
        padded_k = np.pad(known.astype(np.float32), 1)
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                total += padded_v[dy:dy + height, dx:dx + width]
                count += padded_k[dy:dy + height, dx:dx + width]
        grow = ~known & (count > 0)
        values[grow] = total[grow] / count[grow]
        known |= grow
    return values


# --- Blender ---------------------------------------------------------------

def triangles(obj, layer=None):
    """(uvs, world positions) per loop triangle of a mesh object."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    data = (mesh.uv_layers.get(layer) if layer else mesh.uv_layers.active).data
    matrix = obj.matrix_world
    uvs = [[list(data[i].uv) for i in t.loops] for t in mesh.loop_triangles]
    positions = [[list(matrix @ mesh.vertices[i].co) for i in t.vertices] for t in mesh.loop_triangles]
    return np.array(uvs), np.array(positions)


def _select_only(bpy, obj):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for other in bpy.context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def mark_seams(obj, surface='hard_surface'):
    """Angle seams plus material borders and open boundaries; keeps authored seams."""
    import bmesh
    require(surface in SEAM_ANGLE, 'Surface must be hard_surface or organic')
    limit = math.radians(SEAM_ANGLE[surface])
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.normal_update()
    for edge in bm.edges:
        faces = edge.link_faces
        if len(faces) != 2 or faces[0].material_index != faces[1].material_index or edge.calc_face_angle(0.0) > limit:
            edge.seam = True
    seams = sum(e.seam for e in bm.edges)
    bm.to_mesh(obj.data)
    bm.free()
    return seams


def pack_atlas(obj, *, surface='hard_surface', resolution=1024, udim=False, tier='HERO'):
    """Unwrap on the seams, pack, and audit. With `udim`, one tile per material slot."""
    import bpy
    require(obj.type == 'MESH' and obj.data.polygons and obj.data.users == 1, 'Unwrap needs a single-user mesh')
    require(128 <= resolution <= 8192, 'Resolution must be 128..8192')
    mesh = obj.data
    mark_seams(obj, surface)
    layer = mesh.uv_layers.get(_UV) or mesh.uv_layers.new(name=_UV)
    mesh.uv_layers.active = layer
    layer.active_render = True
    slots = sorted({p.material_index for p in mesh.polygons}) if udim else [None]
    require(len(slots) <= 100, 'UDIM budget is 100 tiles')
    _select_only(bpy, obj)
    margin = ISLAND_GAP_PX / resolution
    hidden = [p.hide for p in mesh.polygons]
    try:
        for slot in slots:
            for p in mesh.polygons:
                p.select = slot is None or p.material_index == slot
            for e in mesh.edges:
                e.select = False
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.context.tool_settings.mesh_select_mode = (False, False, True)
            bpy.context.tool_settings.use_uv_select_sync = True
            bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=margin)
            bpy.ops.uv.average_islands_scale()
            bpy.ops.uv.pack_islands(rotate=True, margin_method='FRACTION', margin=margin, shape_method='CONCAVE')
            bpy.ops.object.mode_set(mode='OBJECT')
    finally:
        if obj.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for p, h in zip(mesh.polygons, hidden):
            p.hide = h
    if udim:
        data = mesh.uv_layers[_UV].data
        for p in mesh.polygons:
            index = slots.index(p.material_index)
            for i in p.loop_indices:
                data[i].uv.x += index % 10
                data[i].uv.y += index // 10
    uvs, positions = triangles(obj, _UV)
    return gate(audit_uv(uvs, positions, AUDIT_RESOLUTION), tier)


def _save(bpy, image, path, *, exr=False, color=False):
    scene = bpy.context.scene
    settings, view = scene.render.image_settings, scene.view_settings
    old = (settings.file_format, settings.color_mode, settings.color_depth, view.view_transform, view.look,
           view.exposure, view.gamma)
    try:
        settings.file_format = 'OPEN_EXR' if exr else 'PNG'
        settings.color_mode = 'RGB'
        settings.color_depth = '32' if exr else '16'
        view.view_transform = 'Standard' if color else 'Raw'
        view.look, view.exposure, view.gamma = 'None', 0.0, 1.0
        image.save_render(str(path), scene=scene)
    finally:
        (settings.file_format, settings.color_mode, settings.color_depth, view.view_transform, view.look,
         view.exposure, view.gamma) = old


def _principled(tree, output, material):
    """The Principled shader that feeds the output; node names are not trusted."""
    links = output.inputs['Surface'].links
    if links and links[0].from_node.type == 'BSDF_PRINCIPLED':
        return links[0].from_node
    found = [n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED']
    require(len(found) == 1, 'This bake needs exactly one Principled material: ' + material.name)
    return found[0]


def _emit_override(material, kind):
    """Temporarily drive the material output with an emission of one data channel."""
    tree = material.node_tree
    output = tree.get_output_node('CYCLES')
    require(output is not None, 'Material has no output: ' + material.name)
    # Resolve before touching the tree, so a refusal leaves no stray nodes behind.
    shader = _principled(tree, output, material) if kind in ('albedo', 'metallic') else None
    # Albedo is the authored base colour: the DIFFUSE pass would darken metals to black.
    previous = output.inputs['Surface'].links[0].from_socket if output.inputs['Surface'].links else None
    emission = tree.nodes.new('ShaderNodeEmission')
    added = [emission]
    if kind in ('albedo', 'metallic'):
        source = shader.inputs['Base Color' if kind == 'albedo' else 'Metallic']
        if source.links:
            tree.links.new(source.links[0].from_socket, emission.inputs['Color'])
        else:
            value = source.default_value
            emission.inputs['Color'].default_value = tuple(value) if kind == 'albedo' else (value, value, value, 1)
    else:       # curvature: Cycles pointiness, 0.5 on flat surfaces
        geometry = tree.nodes.new('ShaderNodeNewGeometry')
        added.append(geometry)
        tree.links.new(geometry.outputs['Pointiness'], emission.inputs['Color'])
    tree.links.new(emission.outputs[0], output.inputs['Surface'])

    def restore():
        if previous is not None:
            tree.links.new(previous, output.inputs['Surface'])
        for node in added:
            tree.nodes.remove(node)
    return restore


def _displacement(bpy, low, high, resolution, reach):
    """Signed distance from the low surface to the high surface along low normals.

    Only triangles of the tile currently slid into the unit square contribute.
    """
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = high.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        tree = BVHTree.FromPolygons([high.matrix_world @ v.co for v in mesh.vertices],
                                    [tuple(t.vertices) for t in mesh.loop_triangles], all_triangles=True)
    finally:
        evaluated.to_mesh_clear()
    lm = low.data
    lm.calc_loop_triangles()
    uv = lm.uv_layers[_UV].data
    normals = lm.corner_normals
    matrix, rotate = low.matrix_world, low.matrix_world.to_3x3().inverted_safe().transposed()
    out = np.zeros((resolution, resolution), np.float32)
    known = np.zeros((resolution, resolution), bool)
    covered = missed = 0
    for tri in lm.loop_triangles:
        coords = np.array([list(uv[i].uv) for i in tri.loops])
        if np.floor(coords.mean(0)).any():
            continue          # another UDIM tile
        hit = _raster(coords, resolution)
        if hit is None:
            continue
        points = np.array([list(matrix @ lm.vertices[i].co) for i in tri.vertices])
        directions = np.array([list((rotate @ Vector(normals[i].vector)).normalized()) for i in tri.loops])
        for x, y, bary in zip(*hit):
            p, n = Vector(bary @ points), Vector(bary @ directions).normalized()
            found = []
            for sign in (1.0, -1.0):
                location = tree.ray_cast(p - n * sign * 1e-5, n * sign, reach)[0]
                if location is not None:
                    found.append((location - p).dot(n))
            covered += 1
            if found:
                out[y, x] = min(found, key=abs)
                known[y, x] = True
            else:
                missed += 1
    require(missed <= covered * MAX_MISS,
            f'Displacement rays missed the high surface on {missed}/{covered} texels; raise cage_extrusion')
    return dilate(out, known)


def bake(obj, out_dir, *, maps=MAPS[:4], resolution=1024, high=None, cage_extrusion=0.02, samples=16,
         tier='HERO'):
    """Bake the listed maps of `obj` (optionally from `high`), one file per UDIM tile.

    The atlas is re-audited first: a failing layout is refused unless `tier` is
    BACKGROUND, so hand-edited or overlapping UVs cannot reach the baker. Colour and data maps are 16-bit PNG; displacement is 32-bit float EXR and
    needs `high`. Scene and material state is restored afterwards.
    """
    import bpy
    require(obj.type == 'MESH' and obj.data.uv_layers.get(_UV) is not None, 'Run pack_atlas before baking')
    require(maps and set(maps) <= set(MAPS) and len(set(maps)) == len(maps), 'Unknown bake map')
    require('displacement' not in maps or high is not None, 'Displacement needs a high-resolution source')
    materials = [s.material for s in obj.material_slots]
    require(materials and all(m is not None and m.use_nodes for m in materials), 'Baking needs node materials')
    verdict = gate(audit_uv(*triangles(obj, _UV), AUDIT_RESOLUTION), tier)
    require(verdict['passed'], 'UV audit gate failed: ' + '; '.join(verdict['failures']))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    data = obj.data.uv_layers[_UV].data
    original = np.empty(len(data) * 2, np.float32)
    data.foreach_get('uv', original)
    tile_of = np.zeros((len(data), 2))
    for p in obj.data.polygons:
        loops = list(p.loop_indices)
        tile_of[loops] = np.floor(original.reshape(-1, 2)[loops].mean(0))
    scene = bpy.context.scene
    engine = scene.render.engine
    scene.render.engine = 'CYCLES'
    cycles = scene.cycles
    old_cycles = (cycles.samples, cycles.use_denoising, cycles.device)
    cycles.samples, cycles.use_denoising, cycles.device = samples, False, 'CPU'
    previous_uv = obj.data.uv_layers.active.name
    obj.data.uv_layers.active = obj.data.uv_layers[_UV]
    written = {}
    try:
        for tile in sorted({tuple(t) for t in tile_of}):
            number = 1001 + int(tile[0]) + 10 * int(tile[1])
            # Bake one tile at a time by sliding it into the unit square.
            shifted = original.reshape(-1, 2) - np.asarray(tile, np.float32)
            data.foreach_set('uv', shifted.astype(np.float32).ravel())
            obj.data.update()
            for kind in maps:
                path = out / f"{kind}_{number}.{'exr' if kind == 'displacement' else 'png'}"
                image = bpy.data.images.new(f'bake_{kind}_{number}', resolution, resolution,
                                            alpha=False, float_buffer=True,
                                            is_data=kind != 'albedo')
                nodes, restores = [], []
                try:
                    if kind == 'displacement':
                        values = _displacement(bpy, obj, high, resolution, max(cage_extrusion * 4, 1e-3))
                        rgba = np.ones((resolution, resolution, 4), np.float32)
                        rgba[..., :3] = values[..., None]
                        image.pixels.foreach_set(rgba.ravel())
                        _save(bpy, image, path, exr=True)
                    else:
                        for material in materials:
                            node = material.node_tree.nodes.new('ShaderNodeTexImage')
                            node.image = image
                            material.node_tree.nodes.active = node
                            nodes.append((material, node))
                        if kind in ('albedo', 'metallic', 'curvature'):
                            restores = [_emit_override(m, kind) for m in dict.fromkeys(materials)]
                        _select_only(bpy, obj)
                        options = {'margin': MARGIN_PX, 'margin_type': 'ADJACENT_FACES', 'use_clear': True}
                        if high is not None:
                            high.select_set(True)
                            options.update(use_selected_to_active=True, cage_extrusion=cage_extrusion,
                                           max_ray_distance=cage_extrusion * 4)
                        bake_type = {'normal': 'NORMAL', 'ao': 'AO', 'roughness': 'ROUGHNESS'}.get(kind, 'EMIT')
                        if kind == 'normal':
                            options['normal_space'] = 'TANGENT'
                        require('FINISHED' in bpy.ops.object.bake(type=bake_type, **options),
                                'Cycles bake failed: ' + kind)
                        _save(bpy, image, path, color=kind == 'albedo')
                finally:
                    for restore in restores:
                        restore()
                    for material, node in nodes:
                        material.node_tree.nodes.remove(node)
                    bpy.data.images.remove(image)
                written.setdefault(kind, []).append(path.name)
    finally:
        data.foreach_set('uv', original)
        obj.data.uv_layers.active = obj.data.uv_layers[previous_uv]
        obj.data.update()
        cycles.samples, cycles.use_denoising, cycles.device = old_cycles
        scene.render.engine = engine
    return written
