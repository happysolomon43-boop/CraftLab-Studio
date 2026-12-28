"""Terrain, hydrology, rocks, foliage, weathering and vistas (W0, W5, W6).

Metres, right-handed, Z up. Everything is deterministic for a given spec and
seed. No Blender calls happen here; the assembler turns these records into
objects. A heightfield row is +Y and a column is +X from ``origin_xy_m``.
"""
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from fabrication_engine.contracts import color, fields, identifier, integer, number, require, text, vector

from . import solids

TERRAIN_SCHEMA = 'terrain/v1'
MAX_SAMPLES = 750_000
DEEP_WATER_M = 0.3
EROSION_BATCH = 256
SPLINE_KINDS = ('road', 'path', 'waterway')
MASKS = ('slope_rad', 'mean_curvature', 'flow_accumulation', 'moisture')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _smooth(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _seed(value):
    return integer(value, 0, 2**63 - 1, 'seed')


@dataclass
class TerrainField:
    heights: np.ndarray                    # (rows, cols) float32 metres
    cell: float
    origin: tuple
    keep_out: list = field(default_factory=list)
    water: np.ndarray = None               # (rows, cols) water surface z, NaN when dry
    splines: list = field(default_factory=list)
    spec_sha256: str = ''
    seed: int = 0
    masks: dict = field(default_factory=dict)
    pads: list = field(default_factory=list)    # what grade_building_pads did, one row per pad

    def __post_init__(self):
        self.heights = np.asarray(self.heights, np.float32)
        if self.water is None:
            self.water = np.full(self.heights.shape, np.nan, np.float32)

    @property
    def shape(self):
        return self.heights.shape

    @property
    def extent_m(self):
        rows, cols = self.shape
        x, y = self.origin
        return (x, y, x + (cols - 1) * self.cell, y + (rows - 1) * self.cell)

    def nodes_xy(self):
        rows, cols = self.shape
        x = self.origin[0] + np.arange(cols) * self.cell
        y = self.origin[1] + np.arange(rows) * self.cell
        return np.meshgrid(x, y)

    def sample(self, xy, grid=None):
        """Bilinear value of ``grid`` (default: height) at world points (N, 2)."""
        grid = self.heights if grid is None else grid
        xy = np.asarray(xy, float).reshape(-1, 2)
        rows, cols = self.shape
        u = np.clip((xy[:, 0] - self.origin[0]) / self.cell, 0, cols - 1)
        v = np.clip((xy[:, 1] - self.origin[1]) / self.cell, 0, rows - 1)
        i, j = np.minimum(u.astype(int), cols - 2), np.minimum(v.astype(int), rows - 2)
        u, v = u - i, v - j
        return ((grid[j, i] * (1 - u) + grid[j, i + 1] * u) * (1 - v)
                + (grid[j + 1, i] * (1 - u) + grid[j + 1, i + 1] * u) * v)

    def normals(self, xy):
        h = self.cell / 2
        xy = np.asarray(xy, float).reshape(-1, 2)
        dx = (self.sample(xy + (h, 0)) - self.sample(xy - (h, 0))) / (2 * h)
        dy = (self.sample(xy + (0, h)) - self.sample(xy - (0, h))) / (2 * h)
        n = np.stack([-dx, -dy, np.ones(len(xy))], axis=1)
        return n / np.linalg.norm(n, axis=1, keepdims=True)

    def excluded(self, xy, margin=0.0, body=0.0):
        """Whether each point lies in a corridor (road, path, water) or a reserved footprint.

        ``body`` is the reach of whatever is being placed. It widens footprints
        only, so a crown may overhang a road but never enters a wall.
        """
        xy = np.asarray(xy, float).reshape(-1, 2)
        out = np.zeros(len(xy), bool)
        for volume in self.keep_out:
            if 'polygon_m' in volume:
                ring = np.asarray(volume['polygon_m'], float)
                out |= _in_polygon(xy, ring)
                line, extra = np.vstack([ring, ring[:1]]), margin + body
            else:
                line, extra = np.asarray(volume['polyline_m'], float), margin
            distance, _ = _to_polyline(xy, line)
            out |= distance <= volume['radius_m'] + extra
        return out

    def reserve(self, volumes):
        """A copy of the terrain with extra keep-out volumes; heights are shared, not reshaped."""
        return TerrainField(self.heights, self.cell, self.origin, list(self.keep_out) + list(volumes), self.water,
                            list(self.splines), self.spec_sha256, self.seed, dict(self.masks), list(self.pads))

    def water_depth(self):
        return np.where(np.isnan(self.water), 0.0, np.maximum(self.water - self.heights, 0.0))

    def mesh(self):
        """Triangles for rendering and navigation; deep water is not walkable."""
        rows, cols = self.shape
        x, y = self.nodes_xy()
        vertices = np.stack([x, y, self.heights.astype(float)], axis=-1).reshape(-1, 3)
        index = np.arange(rows * cols).reshape(rows, cols)
        a, b = index[:-1, :-1].ravel(), index[:-1, 1:].ravel()
        c, d = index[1:, 1:].ravel(), index[1:, :-1].ravel()
        triangles = np.stack([np.stack([a, b, c], 1), np.stack([a, c, d], 1)], 1).reshape(-1, 3)
        deep = self.water_depth().ravel() > DEEP_WATER_M
        return {'id': 'terrain', 'vertices': vertices, 'triangles': triangles,
                'walkable_triangles': (~deep[triangles].any(axis=1)).tolist()}

    def water_mesh(self):
        """A flat-per-station water surface over every wet cell, or None."""
        wet = ~np.isnan(self.water)
        cells = wet[:-1, :-1] & wet[:-1, 1:] & wet[1:, 1:] & wet[1:, :-1]
        if not cells.any():
            return None
        x, y = self.nodes_xy()
        rows, cols = self.shape
        j, i = np.nonzero(cells)
        corners = np.stack([j * cols + i, j * cols + i + 1, (j + 1) * cols + i + 1, (j + 1) * cols + i], 1)
        used, local = np.unique(corners, return_inverse=True)
        local = local.reshape(corners.shape)
        vertices = np.stack([x.ravel()[used], y.ravel()[used], self.water.ravel()[used].astype(float)], 1)
        triangles = np.concatenate([local[:, [0, 1, 2]], local[:, [0, 2, 3]]])
        return {'id': 'water', 'vertices': vertices, 'triangles': triangles}

    def update_masks(self):
        h = self.heights.astype(float)
        hy, hx = np.gradient(h, self.cell)
        hxy, hxx = np.gradient(hx, self.cell)
        hyy, _ = np.gradient(hy, self.cell)
        slope = np.arctan(np.hypot(hx, hy))
        curvature = ((1 + hy**2) * hxx - 2 * hx * hy * hxy + (1 + hx**2) * hyy) / (2 * (1 + hx**2 + hy**2)**1.5)
        flow = _flow_accumulation(h)
        wetness = np.log(flow) / max(np.log(flow).max(), 1e-9)
        moisture = np.clip(wetness * (1 - slope / (math.pi / 2)), 0, 1)
        if (~np.isnan(self.water)).any():
            x, y = self.nodes_xy()
            points = np.stack([x.ravel(), y.ravel()], 1)
            near = np.zeros(len(points))
            for spline in self.splines:
                if spline['kind'] == 'waterway':
                    distance, _ = _to_polyline(points, np.asarray(spline['samples_m'], float)[:, :2])
                    near = np.maximum(near, _smooth(1 - (distance - spline['width_m'] / 2) / 8.0))
            moisture = np.maximum(moisture, near.reshape(h.shape))
        self.masks = {'slope_rad': slope.astype(np.float32), 'mean_curvature': curvature.astype(np.float32),
                      'flow_accumulation': flow.astype(np.float32), 'moisture': moisture.astype(np.float32)}
        return self.masks

    def evidence(self):
        return {'schema': TERRAIN_SCHEMA, 'spec_sha256': self.spec_sha256, 'seed': self.seed,
                'shape': list(self.shape), 'cell_size_m': self.cell, 'origin_xy_m': list(self.origin),
                'heights_sha256': _sha(self.heights.tobytes()), 'water_sha256': _sha(self.water.tobytes()),
                'keep_out_sha256': _sha(_canonical(self.keep_out))}

    def save(self, directory):
        """Write ``heights.npy``, mask sidecars and ``terrain.json`` with their hashes."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        arrays = {'heights': self.heights, 'water': self.water, **{k: self.masks[k] for k in MASKS}}
        files = {}
        for name, array in arrays.items():
            path = directory / f'{name}.npy'
            np.save(path, np.ascontiguousarray(array, np.float32), allow_pickle=False)
            files[path.name] = _sha(path.read_bytes())
        manifest = {**self.evidence(), 'keep_out': self.keep_out, 'splines': self.splines, 'pads': self.pads,
                    'files': files}
        (directory / 'terrain.json').write_bytes(_canonical(manifest) + b'\n')
        return manifest


def load_field(directory):
    """Reopen a saved terrain, refusing any file that changed."""
    directory = Path(directory)
    manifest = json.loads((directory / 'terrain.json').read_text(encoding='utf-8'))
    require(manifest.get('schema') == TERRAIN_SCHEMA, 'Not a terrain/v1 manifest')
    arrays = {}
    for name, sha in manifest['files'].items():
        require(Path(name).name == name and name.endswith('.npy'), 'Unsafe terrain file name')
        require(_sha((directory / name).read_bytes()) == sha, f'Terrain file changed: {name}')
        arrays[name[:-4]] = np.load(directory / name, allow_pickle=False)
    result = TerrainField(arrays['heights'], manifest['cell_size_m'], tuple(manifest['origin_xy_m']),
                          manifest['keep_out'], arrays['water'], manifest['splines'], manifest['spec_sha256'],
                          manifest['seed'], {k: arrays[k] for k in MASKS}, manifest.get('pads', []))
    require(result.evidence()['keep_out_sha256'] == manifest['keep_out_sha256'], 'Terrain keep-out changed')
    return result


def _flow_accumulation(h):
    """D8 drainage: each cell passes its water to the steepest lower neighbour."""
    rows, cols = h.shape
    padded = np.pad(h, 1, constant_values=np.inf)
    best_drop = np.zeros_like(h)
    target = np.full(h.shape, -1, np.int64)
    index = np.arange(h.size).reshape(h.shape)
    for dy, dx in ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)):
        neighbour = padded[1 + dy:1 + dy + rows, 1 + dx:1 + dx + cols]
        drop = (h - neighbour) / math.hypot(dx, dy)
        better = drop > best_drop
        best_drop[better] = drop[better]
        target[better] = index[better] + dy * cols + dx
    flow = [1.0] * h.size
    receiver = target.ravel().tolist()
    for cell in np.argsort(-h.ravel(), kind='stable').tolist():
        to = receiver[cell]
        if to >= 0:
            flow[to] += flow[cell]
    return np.array(flow).reshape(h.shape)


# ---- generation ------------------------------------------------------------
def _value_noise(rng, x, y, period):
    """Smooth lattice noise in [0, 1] sampled at (x, y) with the given feature size."""
    u, v = x / period, y / period
    i, j = np.floor(u).astype(int), np.floor(v).astype(int)
    fu, fv = u - i, v - j
    lattice = rng.random((int(j.max() - j.min()) + 2, int(i.max() - i.min()) + 2))
    i, j = i - i.min(), j - j.min()
    su, sv = fu * fu * fu * (fu * (fu * 6 - 15) + 10), fv * fv * fv * (fv * (fv * 6 - 15) + 10)
    top = lattice[j, i] * (1 - su) + lattice[j, i + 1] * su
    bottom = lattice[j + 1, i] * (1 - su) + lattice[j + 1, i + 1] * su
    return top * (1 - sv) + bottom * sv


def _procedural(source, x, y, rng):
    fields(source, ('kind', 'feature_m'), ('octaves', 'gain', 'ridged'), 'procedural source')
    feature = number(source['feature_m'], 1, 100_000, 'feature_m')
    octaves = integer(source.get('octaves', 5), 1, 9, 'octaves')
    gain = number(source.get('gain', 0.5), 0.1, 0.9, 'gain')
    ridged = source.get('ridged', False)
    require(type(ridged) is bool, 'ridged must be true or false')
    total, weight, amplitude = np.zeros(x.shape), 0.0, 1.0
    for octave in range(octaves):
        layer = _value_noise(rng, x, y, feature / 2**octave)
        if ridged:
            layer = 1 - np.abs(2 * layer - 1)
        total += amplitude * layer
        weight += amplitude
        amplitude *= gain
    total /= weight
    low, high = total.min(), total.max()
    return (total - low) / (high - low) if high > low else np.zeros_like(total)


def _from_file(source, shape, root):
    fields(source, ('kind', 'path', 'sha256'), label='heightmap source')
    name = text(source['path'], 'heightmap path', 512)
    require(not Path(name).is_absolute() and '..' not in Path(name).parts, 'Heightmap path must stay in the project')
    require(root is not None, 'A file heightmap needs a project root')
    path = Path(root) / name
    require(path.is_file() and not path.is_symlink(), 'Heightmap is not a regular file')
    require(_sha(path.read_bytes()) == source['sha256'], 'Heightmap differs from the reviewed SHA-256')
    if path.suffix.lower() == '.npy':
        data = np.load(path, allow_pickle=False)
        require(data.dtype == np.float32, '.npy heightmaps must be float32')
    elif path.suffix.lower() == '.exr':
        data = _read_exr(path)
    else:
        raise ValueError('Heightmaps are float32 .npy or .exr')
    require(data.shape == shape and np.isfinite(data).all(), f'Heightmap must be finite and {shape[1]}x{shape[0]}')
    return data.astype(float)


def _read_exr(path):
    try:
        import bpy
    except ImportError as exc:
        raise ValueError('Reading .exr heightmaps needs Blender; export a float32 .npy instead') from exc
    image = bpy.data.images.load(str(path))
    try:
        image.colorspace_settings.name = 'Non-Color'
        width, height = image.size
        pixels = np.empty(width * height * image.channels, np.float32)
        image.pixels.foreach_get(pixels)
        return pixels.reshape(height, width, image.channels)[:, :, 0]
    finally:
        bpy.data.images.remove(image)


def _hydraulic(h, params, rng):
    """Droplet erosion on a height grid in cell units. Sediment is never created or lost."""
    fields(params, ('droplets',), ('inertia', 'capacity', 'deposition', 'erosion', 'evaporation', 'lifetime'),
           'erosion')
    droplets = integer(params['droplets'], 0, 2_000_000, 'droplets')
    inertia = number(params.get('inertia', 0.05), 0, 0.99, 'inertia')
    capacity = number(params.get('capacity', 4.0), 0.1, 64, 'capacity')
    deposition = number(params.get('deposition', 0.3), 0.01, 1, 'deposition')
    erosion = number(params.get('erosion', 0.3), 0.01, 1, 'erosion')
    evaporation = number(params.get('evaporation', 0.02), 0, 0.5, 'evaporation')
    lifetime = integer(params.get('lifetime', 30), 1, 200, 'lifetime')
    rows, cols = h.shape
    flat = h.ravel()                                                  # view: edits land in h

    def corners(x, y):
        i, j = x.astype(int), y.astype(int)
        u, v = x - i, y - j
        base = j * cols + i
        index = np.stack([base, base + 1, base + cols, base + cols + 1])
        weight = np.stack([(1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v])
        return index, weight, u, v

    def spread(index, weight, amount):
        np.add.at(flat, index.ravel(), (weight * amount).ravel())

    for start in range(0, droplets, EROSION_BATCH):
        n = min(EROSION_BATCH, droplets - start)
        x = rng.random(n) * (cols - 1.000001)
        y = rng.random(n) * (rows - 1.000001)
        dx, dy = np.zeros(n), np.zeros(n)
        speed, water, sediment = np.ones(n), np.ones(n), np.zeros(n)
        for _ in range(lifetime):
            index, weight, u, v = corners(x, y)
            a, b, c, d = flat[index]
            height = (flat[index] * weight).sum(axis=0)
            gx = (b - a) * (1 - v) + (d - c) * v
            gy = (c - a) * (1 - u) + (d - b) * u
            dx, dy = dx * inertia - gx * (1 - inertia), dy * inertia - gy * (1 - inertia)
            norm = np.hypot(dx, dy)
            angle = rng.random(len(x)) * 2 * math.pi
            still = norm < 1e-12
            dx = np.where(still, np.cos(angle), dx / np.where(still, 1, norm))
            dy = np.where(still, np.sin(angle), dy / np.where(still, 1, norm))
            nx, ny = x + dx, y + dy
            inside = (nx >= 0) & (ny >= 0) & (nx < cols - 1) & (ny < rows - 1)
            if not inside.all():                                      # settle before leaving the map
                spread(index[:, ~inside], weight[:, ~inside], sediment[~inside])
            index, weight, height = index[:, inside], weight[:, inside], height[inside]
            x, y, dx, dy = nx[inside], ny[inside], dx[inside], dy[inside]
            speed, water, sediment = speed[inside], water[inside], sediment[inside]
            if not len(x):
                break
            new_index, new_weight, _, _ = corners(x, y)
            delta = (flat[new_index] * new_weight).sum(axis=0) - height
            room = np.maximum(-delta, 0.01) * speed * water * capacity
            uphill = delta > 0
            drop = np.where(uphill, np.minimum(delta, sediment), np.maximum(sediment - room, 0) * deposition)
            take = np.where(~uphill & (sediment < room), np.minimum((room - sediment) * erosion,
                                                                  np.maximum(-delta, 0)), 0.0)
            spread(index, weight, drop - take)
            sediment = sediment - drop + take
            speed = np.sqrt(np.maximum(speed * speed - delta * 4.0, 0.0))
            water = water * (1 - evaporation)
        if len(x):                                                    # end of life: deposit the rest
            index, weight, _, _ = corners(x, y)
            spread(index, weight, sediment)
    return h


def _thermal(h, params, cell):
    """Move material downhill until no neighbour difference exceeds the talus slope."""
    fields(params, ('max_slope_tan',), ('iterations',), 'thermal')
    limit = number(params['max_slope_tan'], 0.05, 20, 'max_slope_tan')
    iterations = integer(params.get('iterations', 200), 1, 5000, 'thermal iterations')
    offsets = ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))
    rows, cols = h.shape

    def views(dy, dx):
        source = (slice(max(0, -dy), rows - max(0, dy)), slice(max(0, -dx), cols - max(0, dx)))
        target = (slice(max(0, dy), rows + min(0, dy)), slice(max(0, dx), cols + min(0, dx)))
        return source, target

    for _ in range(iterations):
        excess, total, largest = [], np.zeros_like(h), np.zeros_like(h)
        for dy, dx in offsets:
            source, target = views(dy, dx)
            over = np.maximum(h[source] - h[target] - limit * cell * math.hypot(dx, dy), 0.0)
            excess.append((source, target, over))
            total[source] += over
            largest[source] = np.maximum(largest[source], over)
        if largest.max() <= 1e-4 * cell:
            break
        share = np.divide(0.5 * largest, total, out=np.zeros_like(h), where=total > 0)
        change = np.zeros_like(h)
        for source, target, over in excess:
            moved = over * share[source]
            change[source] -= moved
            change[target] += moved
        # Damped: many cells exchange at once, and undamped updates ring.
        h += 0.7 * change
    return h


def build_heightmap(spec, seed, root=None):
    """Heightfield from a procedural source or a reviewed file, then erosion and talus."""
    fields(spec, ('schema', 'width', 'height', 'cell_size_m', 'z_scale_m', 'source'),
           ('origin_xy_m', 'base_z_m', 'erosion', 'thermal'), 'terrain spec')
    require(spec['schema'] == TERRAIN_SCHEMA, f'Expected schema {TERRAIN_SCHEMA}')
    cols = integer(spec['width'], 8, 2049, 'width (samples)')
    rows = integer(spec['height'], 8, 2049, 'height (samples)')
    require(cols * rows <= MAX_SAMPLES, f'Terrain budget is {MAX_SAMPLES} samples')
    cell = float(number(spec['cell_size_m'], 0.05, 50.0, 'cell_size_m'))
    scale = float(number(spec['z_scale_m'], 0.0, 9000.0, 'z_scale_m'))
    base = float(number(spec.get('base_z_m', 0.0), -10_000, 10_000, 'base_z_m'))
    origin = tuple(float(v) for v in vector(spec.get('origin_xy_m', [0.0, 0.0]), 2, -1e6, 1e6, 'origin_xy_m'))
    seed = _seed(seed)
    rng = np.random.default_rng(seed)
    source = spec['source']
    require(isinstance(source, dict) and source.get('kind') in ('procedural', 'file'),
            'Terrain source is procedural or file')
    if source['kind'] == 'procedural':
        x, y = np.meshgrid(np.arange(cols) * cell, np.arange(rows) * cell)
        heights = _procedural(source, x, y, rng) * scale
    else:
        heights = _from_file(source, (rows, cols), root) * scale
    grid = heights / cell                                             # erosion works in cell units
    if 'erosion' in spec:
        _hydraulic(grid, spec['erosion'], rng)
    heights = grid * cell
    if 'thermal' in spec:
        _thermal(heights, spec['thermal'], cell)
    result = TerrainField((heights + base).astype(np.float32), cell, origin,
                          spec_sha256=_sha(_canonical(spec)), seed=seed)
    result.update_masks()
    return result


# ---- splines ---------------------------------------------------------------
def _to_polyline(points, line):
    """Distance from each point to a polyline, and the arc length of the closest spot."""
    start, end = line[:-1], line[1:]
    edge = end - start
    length2 = np.maximum((edge ** 2).sum(1), 1e-12)
    along = np.r_[0.0, np.cumsum(np.sqrt((edge ** 2).sum(1)))]
    best, where = np.full(len(points), np.inf), np.zeros(len(points))
    for base in range(0, len(points), 20_000):
        p = points[base:base + 20_000]
        t = np.clip(((p[:, None, :] - start) * edge).sum(-1) / length2, 0, 1)
        gap = p[:, None, :] - (start + t[..., None] * edge)
        d = np.sqrt((gap ** 2).sum(-1))
        k = np.argmin(d, axis=1)
        row = np.arange(len(p))
        best[base:base + len(p)] = d[row, k]
        where[base:base + len(p)] = along[k] + t[row, k] * np.sqrt(length2[k])
    return best, where


def _curve(points, kind, spacing):
    """Dense samples along a centripetal Catmull-Rom or cubic Bezier spline."""
    p = np.asarray(points, float)
    pieces = []
    if kind == 'bezier':
        require(len(p) >= 4 and (len(p) - 1) % 3 == 0, 'Bezier splines need 3k+1 control points')
        for i in range(0, len(p) - 1, 3):
            a, b, c, d = p[i:i + 4]
            rough = np.linalg.norm(b - a) + np.linalg.norm(c - b) + np.linalg.norm(d - c)
            t = np.linspace(0, 1, max(2, int(rough / spacing) + 1))[:, None]
            pieces.append((1 - t)**3 * a + 3 * (1 - t)**2 * t * b + 3 * (1 - t) * t**2 * c + t**3 * d)
    else:
        require(kind == 'catmull_rom', 'Spline curve is catmull_rom or bezier')
        q = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
        for i in range(1, len(q) - 2):
            a, b, c, d = q[i - 1:i + 3]
            t0 = 0.0
            t1 = t0 + math.sqrt(max(np.linalg.norm(b - a), 1e-9))
            t2 = t1 + math.sqrt(max(np.linalg.norm(c - b), 1e-9))
            t3 = t2 + math.sqrt(max(np.linalg.norm(d - c), 1e-9))
            t = np.linspace(t1, t2, max(2, int(np.linalg.norm(c - b) / spacing) + 2))[:, None]
            a1 = (t1 - t) / (t1 - t0) * a + (t - t0) / (t1 - t0) * b
            a2 = (t2 - t) / (t2 - t1) * b + (t - t1) / (t2 - t1) * c
            a3 = (t3 - t) / (t3 - t2) * c + (t - t2) / (t3 - t2) * d
            b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
            b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
            pieces.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    line = np.vstack([pieces[0]] + [s[1:] for s in pieces[1:]])
    keep = np.r_[True, np.linalg.norm(np.diff(line, axis=0), axis=1) > 1e-9]
    return line[keep]


def _profile(field_, line, kind, width, grade):
    """Longitudinal heights along the centre line: smooth, within grade, water runs downhill."""
    z = field_.sample(line).astype(float)
    step = np.linalg.norm(np.diff(line, axis=0), axis=1)
    window = max(1, int(round(width / max(step.mean(), 1e-6))))
    if window > 1:
        padded = np.pad(z, window, mode='edge')
        kernel = np.ones(2 * window + 1) / (2 * window + 1)
        z = np.convolve(padded, kernel, mode='valid')
    if kind == 'waterway':
        return np.minimum.accumulate(z)
    forward, backward = z.copy(), z.copy()
    for i in range(1, len(z)):
        forward[i] = np.clip(forward[i], forward[i - 1] - grade * step[i - 1], forward[i - 1] + grade * step[i - 1])
    for i in range(len(z) - 2, -1, -1):
        backward[i] = np.clip(backward[i], backward[i + 1] - grade * step[i], backward[i + 1] + grade * step[i])
    mixed = (forward + backward) / 2                                  # both are within grade, so the mean is
    return mixed


def carve_splines(field_, splines):
    """Cut and fill road, path and waterway corridors into a copy of the terrain."""
    require(isinstance(splines, list) and len(splines) <= 64, 'Give up to 64 splines')
    result = TerrainField(field_.heights.copy(), field_.cell, field_.origin, list(field_.keep_out),
                          field_.water.copy(), list(field_.splines), field_.spec_sha256, field_.seed)
    x, y = result.nodes_xy()
    nodes = np.stack([x.ravel(), y.ravel()], 1)
    x0, y0, x1, y1 = result.extent_m
    seen = {s['id'] for s in result.splines}
    for raw in splines:
        fields(raw, ('id', 'kind', 'points_m', 'width_m'),
               ('curve', 'bank_slope', 'shoulder_blend_m', 'bed_depth_m', 'water_depth_m', 'max_grade',
                'max_cut_reach_m'), 'spline')
        name = identifier(raw['id'])
        require(name not in seen, f'Duplicate spline {name}')
        seen.add(name)
        kind = raw['kind']
        require(kind in SPLINE_KINDS, 'Spline kind is road, path or waterway')
        require(isinstance(raw['points_m'], list) and 2 <= len(raw['points_m']) <= 512, 'Spline needs 2..512 points')
        points = [vector(p, 2, -1e6, 1e6, 'spline point') for p in raw['points_m']]
        require(all(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for p in points), f'Spline {name} leaves the terrain')
        width = float(number(raw['width_m'], 0.3, 200, 'width_m'))
        bank = float(number(raw.get('bank_slope', 0.6), 0.05, 5, 'bank_slope'))
        shoulder = float(number(raw.get('shoulder_blend_m', width / 2), 0, 60, 'shoulder_blend_m'))
        water = kind == 'waterway'
        require(water or not set(raw) & {'bed_depth_m', 'water_depth_m'}, 'Only waterways have a bed or water depth')
        bed = float(number(raw.get('bed_depth_m', 1.0), 0.05, 20, 'bed_depth_m')) if water else 0.0
        depth = float(number(raw.get('water_depth_m', bed * 0.6), 0.02, bed, 'water_depth_m')) if water else 0.0
        require(not water or 'max_grade' not in raw, 'Waterways follow the fall of the land, not a grade limit')
        grade = float(number(raw.get('max_grade', 0.12 if kind == 'road' else 0.3), 0.005, 1.0, 'max_grade'))

        # Cut-and-fill stops here: a road must not reshape a hillside on the far side of the map.
        reach = float(number(raw.get('max_cut_reach_m', max(shoulder, 4 * width, 2 * result.cell)),
                             shoulder, 1000, 'max_cut_reach_m'))

        line = _curve(points, raw.get('curve', 'catmull_rom'), result.cell / 2)
        profile = _profile(result, line, kind, width, grade)
        distance, where = _to_polyline(nodes, line)
        along = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
        target = np.interp(where, along, profile) - bed
        old = result.heights.ravel().astype(float)
        half = width / 2
        outside = np.maximum(distance - half, 0.0)
        limited = np.clip(old, target - bank * outside, target + bank * outside)    # never steeper than the bank
        blend = _smooth(outside / shoulder) if shoulder > 0 else (outside > 0).astype(float)
        new = np.where(distance <= half, target, target * (1 - blend) + limited * blend)
        release = _smooth((outside - 0.75 * reach) / max(0.25 * reach, 1e-6))
        new = new * (1 - release) + old * release
        result.heights = new.reshape(result.shape).astype(np.float32)
        if water:
            level = np.interp(where, along, profile) - bed + depth
            wet = (new < level) & (distance <= half + shoulder)
            flat = result.water.ravel()
            flat[wet] = np.fmin(flat[wet], level[wet])
        result.keep_out.append({'id': name, 'kind': kind, 'polyline_m': np.round(line, 4).tolist(),
                                'radius_m': round(half + shoulder, 4)})
        result.splines.append({'id': name, 'kind': kind, 'width_m': width,
                               'samples_m': np.round(np.column_stack([line, profile - bed]), 4).tolist(),
                               'reach_m': round(half + reach, 4)})
    result.update_masks()
    return result


# ---- placement -------------------------------------------------------------
def _in_polygon(points, ring):
    x, y = points[:, 0], points[:, 1]
    inside = np.zeros(len(points), bool)
    for (ax, ay), (bx, by) in zip(ring, np.roll(ring, -1, axis=0)):
        if ay != by:
            inside ^= ((ay > y) != (by > y)) & (x < ax + (y - ay) * (bx - ax) / (by - ay))
    return inside


def building_footprints(shell=None, kit_instances=(), margin_m=0.3, ground=None):
    """Keep-out volumes for everything built, so nothing is scattered through floors or walls.

    With ``ground`` (the terrain), levels wholly underground reserve nothing above them.
    """
    margin = float(number(margin_m, 0.0, 20.0, 'margin_m'))
    volumes = []
    for level in (shell or {}).get('levels', ()):
        if ground is not None and \
                level['z_base_m'] + level['clear_height_m'] <= float(ground.sample(level['outline_m']).min()):
            continue
        volumes.append({'id': f"building.{level['id']}", 'kind': 'building',
                        'polygon_m': [[float(v) for v in p] for p in level['outline_m']], 'radius_m': margin})
    for index, mesh in enumerate(kit_instances):
        v = np.asarray(mesh['vertices'], float)
        (x0, y0), (x1, y1) = v[:, :2].min(0).tolist(), v[:, :2].max(0).tolist()
        volumes.append({'id': f'kit.{index:04d}', 'kind': 'building',
                        'polygon_m': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], 'radius_m': margin})
    return volumes
PAD_SEAT_M = 0.02          # ground sits this far under a floor, so the two never z-fight
PAD_MIN_MARGIN_M = 0.6     # flat apron outside a building; never less than one and a half cells
PAD_BANK_DEG = 35.0        # steepest bank from a pad back to the natural ground
PAD_MAX_GRADE_M = 6.0      # beyond this the floor is not meant to meet the ground
KIT_SEAT_REACH_M = 0.75    # kit pieces based this close to the ground are seated on it


def _points_under(ring, spacing):
    lo, hi = ring.min(0), ring.max(0)
    steps = np.minimum(np.maximum(((hi - lo) / spacing).astype(int) + 2, 3), 64)
    x, y = np.meshgrid(np.linspace(lo[0], hi[0], steps[0]), np.linspace(lo[1], hi[1], steps[1]))
    points = np.stack([x.ravel(), y.ravel()], 1)
    return np.vstack([points[_in_polygon(points, ring)], ring])


def _ground_levels(field_, levels):
    """The floors that belong on the ground: where outlines stack, only the one nearest the natural surface."""
    rows = []
    for level in levels:
        ring = np.asarray(level['outline_m'], float)
        under = _points_under(ring, field_.cell)
        median = float(np.median(field_.sample(under)))
        if level['z_base_m'] + level['clear_height_m'] <= median:
            continue                                   # wholly buried: a cellar never digs a pit
        rows.append((abs(level['z_base_m'] - median), level['z_base_m'], level['id'], ring, under))
    chosen = []
    for row in sorted(rows, key=lambda r: r[:3]):
        stacked = any(_in_polygon(row[4], other[3]).mean() > 0.25 or _in_polygon(other[4], row[3]).mean() > 0.25
                      for other in chosen)
        if not stacked:
            chosen.append(row)
    return [(row[2], row[3], float(row[1])) for row in chosen]


def grade_building_pads(field_, shell=None, kit_instances=()):
    """A copy of the terrain cut and filled so that ground floors and kit pieces stand on it.

    Each pad is flat to ``floor - PAD_SEAT_M`` across the footprint and a small
    apron, then banks back to the natural surface no steeper than
    ``PAD_BANK_DEG``. Buildings are graded after kit pieces, so a floor always wins.
    """
    result = TerrainField(field_.heights.copy(), field_.cell, field_.origin, list(field_.keep_out),
                          field_.water.copy(), list(field_.splines), field_.spec_sha256, field_.seed,
                          dict(field_.masks), list(field_.pads))
    x, y = result.nodes_xy()
    nodes = np.stack([x.ravel(), y.ravel()], 1)
    x0, y0, x1, y1 = result.extent_m
    margin = max(PAD_MIN_MARGIN_M, 1.5 * result.cell)
    grade = math.tan(math.radians(PAD_BANK_DEG))

    pads = []
    for index, mesh in enumerate(kit_instances):
        v = np.asarray(mesh['vertices'], float)
        (ax, ay), (bx, by) = v[:, :2].min(0), v[:, :2].max(0)
        ring = np.array([(ax, ay), (bx, ay), (bx, by), (ax, by)])
        base = float(v[:, 2].min())
        if abs(base - float(np.median(field_.sample(_points_under(ring, field_.cell))))) <= KIT_SEAT_REACH_M:
            pads.append((f'kit.{index:04d}', 'kit', ring, base))
    buildings = _ground_levels(field_, (shell or {}).get('levels', ()))
    pads += [(name, 'building', ring, floor) for name, ring, floor in buildings]

    locked = np.zeros(len(nodes), bool)               # building aprons already graded stay flat
    for name, kind, ring, floor in pads:
        if ring[:, 0].max() < x0 or ring[:, 0].min() > x1 or ring[:, 1].max() < y0 or ring[:, 1].min() > y1:
            continue                                   # built off the terrain: nothing to grade
        distance, _ = _to_polyline(nodes, np.vstack([ring, ring[:1]]))
        distance = np.where(_in_polygon(nodes, ring), 0.0, distance)
        flat = distance <= margin
        old = result.heights.ravel().astype(float)
        target = floor - PAD_SEAT_M
        moved = old[flat] - target
        deepest = float(np.abs(moved).max()) if moved.size else 0.0
        require(deepest <= PAD_MAX_GRADE_M,
                f'{name}: floor is {deepest:.1f} m from the ground; move it, or set terrain.building_pads to false')
        if kind == 'building':
            for spline in result.splines:
                line = np.asarray(spline['samples_m'], float)[:, :2]
                near, _ = _to_polyline(line, np.vstack([ring, ring[:1]]))
                require(not ((near <= spline['width_m'] / 2) | _in_polygon(line, ring)).any(),
                        f"{name}: the {spline['kind']} {spline['id']} runs through the building")
        blend = np.maximum(2.0 if kind == 'building' else 1.0, np.abs(old - target) * 1.5 / grade)
        weight = _smooth((distance - margin) / blend)        # smoothstep peaks at 1.5x its mean slope
        new = np.where(locked, old, target * (1 - weight) + old * weight)
        result.heights = new.reshape(result.shape).astype(np.float32)
        if kind == 'building':
            locked |= flat
        result.pads.append({'id': name, 'kind': kind, 'floor_z_m': round(floor, 4), 'graded': True,
                            'cut_m': round(float(max(moved.max(), 0.0)), 4) if moved.size else 0.0,
                            'fill_m': round(float(max(-moved.min(), 0.0)), 4) if moved.size else 0.0})
    if pads:
        result.water[result.heights >= result.water] = np.nan     # filled ground is no longer wet
        result.update_masks()
    return result


def family_radius(family):
    """How far the widest variant of a mesh family reaches from its origin, in metres."""
    return round(max(float(np.linalg.norm(np.asarray(m['vertices'], float)[:, :2], axis=1).max())
                     for m in family), 4)


def scatter_points(field_, spec, seed):
    """Deterministic Poisson-disk placement on the terrain that never enters a corridor."""
    fields(spec, ('count', 'min_spacing_m'),
           ('variants', 'scale_range', 'max_slope_deg', 'height_range_m', 'moisture_range', 'clearance_m', 'tints',
            'body_radius_m'),
           'scatter')
    count = integer(spec['count'], 1, 200_000, 'count')
    spacing = float(number(spec['min_spacing_m'], 0.02, 1000, 'min_spacing_m'))
    variants = integer(spec.get('variants', 1), 1, 64, 'variants')
    tints = integer(spec.get('tints', 4), 1, 256, 'tints')
    scale = vector(spec.get('scale_range', [1.0, 1.0]), 2, 0.01, 100, 'scale_range')
    require(scale[0] <= scale[1], 'scale_range is reversed')
    slope = float(number(spec.get('max_slope_deg', 35), 0, 90, 'max_slope_deg'))
    clearance = float(number(spec.get('clearance_m', 0.0), 0, 100, 'clearance_m'))
    body = float(number(spec.get('body_radius_m', 0.0), 0, 100, 'body_radius_m')) * scale[1]
    height = vector(spec.get('height_range_m', [-1e6, 1e6]), 2, -1e6, 1e6, 'height_range_m')
    moisture = vector(spec.get('moisture_range', [0.0, 1.0]), 2, 0, 1, 'moisture_range')
    rng = np.random.default_rng(_seed(seed))
    x0, y0, x1, y1 = field_.extent_m
    wet = field_.water_depth()
    cells, accepted, out = {}, [], []
    for _ in range(40):
        if len(out) >= count:
            break
        batch = max(256, min(20_000, (count - len(out)) * 4))
        xy = np.column_stack([x0 + rng.random(batch) * (x1 - x0), y0 + rng.random(batch) * (y1 - y0)])
        draws = rng.random((batch, 4))
        z = field_.sample(xy)
        ok = (z >= height[0]) & (z <= height[1]) & ~field_.excluded(xy, clearance, body)
        ok &= np.degrees(np.arccos(np.clip(field_.normals(xy)[:, 2], -1, 1))) <= slope
        damp = field_.sample(xy, field_.masks['moisture'])
        ok &= (damp >= moisture[0]) & (damp <= moisture[1]) & (field_.sample(xy, wet) <= 0.0)
        for k in np.flatnonzero(ok):
            px, py = float(xy[k, 0]), float(xy[k, 1])
            key = (int(px // spacing), int(py // spacing))
            if any((px - accepted[i][0])**2 + (py - accepted[i][1])**2 < spacing**2
                   for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in cells.get((key[0] + dx, key[1] + dy), ())):
                continue
            cells.setdefault(key, []).append(len(accepted))
            accepted.append((px, py))
            out.append({'pos_m': [round(px, 4), round(py, 4), round(float(z[k]), 4)],
                        'yaw_rad': round(float(draws[k, 0]) * 2 * math.pi, 5),
                        'scale': round(float(scale[0] + draws[k, 1] * (scale[1] - scale[0])), 5),
                        'variant_idx': int(draws[k, 2] * variants), 'tint_id': int(draws[k, 3] * tints)})
            if len(out) >= count:
                break
    return out


# ---- shared mesh helpers ---------------------------------------------------
def _round(points):
    return [[round(float(v), 6) + 0.0 for v in p] for p in points]


def _corner_uvs(vertices, triangles, tile):
    return solids.box_uvs({'vertices': vertices, 'triangles': triangles}, tile)


def _tile(spec):
    return vector(spec.get('tile_size_m', [1.0, 1.0]), 2, 0.01, 100, 'tile_size_m')


# ---- W0 rock families ------------------------------------------------------
def _icosphere(subdivisions):
    t = (1 + math.sqrt(5)) / 2
    points = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
              (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    faces = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2),
             (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11),
             (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    points = [np.array(p, float) / math.sqrt(1 + t * t) for p in points]
    for _ in range(subdivisions):
        middle, split = {}, []

        def between(a, b):
            key = (min(a, b), max(a, b))
            if key not in middle:
                p = points[a] + points[b]
                middle[key] = len(points)
                points.append(p / np.linalg.norm(p))
            return middle[key]

        for a, b, c in faces:
            ab, bc, ca = between(a, b), between(b, c), between(c, a)
            split += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        faces = split
    return np.array(points), [list(f) for f in faces]


def _lumps(directions, rng, terms=14):
    """Smooth, seamless displacement on the sphere in [-1, 1]."""
    total, weight = np.zeros(len(directions)), 0.0
    for k in range(terms):
        frequency = 1.4 + k * 0.55
        axis = rng.normal(size=3)
        axis /= np.linalg.norm(axis)
        amplitude = 1 / frequency
        total += amplitude * np.sin(directions @ axis * frequency * math.pi + rng.random() * 2 * math.pi)
        weight += amplitude
    return total / weight


def build_rock_family(spec, seed):
    """3-8 closed boulder variants: lumped mass, planar fracture faces and bevelled bedding.

    Each variant sits with its base at z=0, is closed all round and carries
    world-metric box UVs, so it can be turned to any angle without stretching.
    """
    fields(spec, ('id', 'count', 'radius_m', 'material'),
           ('flatten', 'fracture_planes', 'strata', 'roughness', 'subdivisions', 'tile_size_m'), 'rock family')
    name = identifier(spec['id'])
    count = integer(spec['count'], 3, 8, 'rock variants')
    radius = float(number(spec['radius_m'], 0.05, 40, 'radius_m'))
    flatten = float(number(spec.get('flatten', 0.7), 0.2, 2.0, 'flatten'))
    planes = integer(spec.get('fracture_planes', 11), 0, 40, 'fracture_planes')
    rough = float(number(spec.get('roughness', 0.22), 0.0, 0.45, 'roughness'))
    levels = integer(spec.get('subdivisions', 4), 2, 5, 'subdivisions')
    strata = fields(spec.get('strata', {'spacing_m': radius * 0.45, 'depth': 0.09}), ('spacing_m', 'depth'),
                    label='strata')
    spacing = float(number(strata['spacing_m'], 0.02, 20, 'strata spacing_m'))
    depth = float(number(strata['depth'], 0.0, 0.25, 'strata depth'))
    material = identifier(spec['material'])
    tile = _tile(spec)
    directions, faces = _icosphere(levels)
    family = []
    for variant in range(count):
        rng = np.random.default_rng([_seed(seed), variant, 0x524F434B])
        points = directions * (radius * (1 + rough * _lumps(directions, rng)))[:, None]
        points *= np.array([1 + 0.25 * rng.uniform(-1, 1), 1 + 0.25 * rng.uniform(-1, 1), 1.0])
        # Fracture faces: every plane shears off what lies beyond it (a Voronoi-like facet).
        for _ in range(planes):
            normal = rng.normal(size=3)
            normal /= np.linalg.norm(normal)
            offset = radius * rng.uniform(0.66, 0.95)
            beyond = np.maximum(points @ normal - offset, 0.0)
            points -= beyond[:, None] * normal
        points[:, 2] *= flatten
        # Bedding: raised beds with bevelled edges, thin recessed joints between them.
        dip = rng.normal(0.0, 0.12, 2)
        phase = (points[:, 2] + points[:, :2] @ dip) / spacing + rng.random()
        within = phase - np.floor(phase)
        bed = _smooth(within / 0.22) * (1 - _smooth((within - 0.78) / 0.22))
        points[:, :2] *= (1 + depth * (bed - 0.6))[:, None]
        floor = max(points[:, 2].min(), -0.42 * radius * flatten)
        points[:, 2] = np.maximum(points[:, 2], floor) - floor
        vertices = _round(points)
        family.append({'id': f'{name}_{variant}', 'kind': 'mesh', 'layer': 'W0', 'role': 'rock', 'variant': variant,
                       'material': material, 'walkable': False, 'collide': True, 'vertices': vertices,
                       'triangles': [list(f) for f in faces], 'uvs': _corner_uvs(vertices, faces, tile)})
    return family


# ---- W0 foliage families ---------------------------------------------------
class _Plant:
    def __init__(self):
        self.vertices, self.triangles, self.uvs = [], [], []
        self.normals, self.wind, self.slot = [], [], []

    def vertex(self, p, normal, wind):
        self.vertices.append(_round([p])[0])
        n = np.asarray(normal, float)
        self.normals.append(_round([n / max(np.linalg.norm(n), 1e-9)])[0])
        self.wind.append(round(float(min(max(wind, 0.0), 1.0)), 5))
        return len(self.vertices) - 1

    def face(self, ids, uvs, slot):
        self.triangles.append(list(ids))
        self.uvs.append([[round(float(u), 6), round(float(v), 6)] for u, v in uvs])
        self.slot.append(slot)

    def limb(self, path, radii, winds, sides):
        """Closed tapered tube along a polyline with a rotation-minimising frame."""
        side = None
        rings = []
        length = 0.0
        for i, point in enumerate(path):
            tangent = path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]
            tangent /= np.linalg.norm(tangent)
            if side is None:
                side = np.cross(tangent, (1.0, 0.0, 0.0) if abs(tangent[0]) < 0.9 else (0.0, 1.0, 0.0))
            side -= tangent * np.dot(side, tangent)
            side /= np.linalg.norm(side)
            other = np.cross(tangent, side)
            if i:
                length += np.linalg.norm(point - path[i - 1])
            ring = []
            for j in range(sides):
                angle = 2 * math.pi * j / sides
                out = side * math.cos(angle) + other * math.sin(angle)
                ring.append(self.vertex(point + out * radii[i], out, winds[i]))
            rings.append((ring, length, radii[i]))
        for (a, la, ra), (b, lb, _) in zip(rings, rings[1:]):
            around = 2 * math.pi * ra
            for j in range(sides):
                k = (j + 1) % sides
                u0, u1 = around * j / sides, around * (j + 1) / sides
                self.face((a[j], a[k], b[k]), ((u0, la), (u1, la), (u1, lb)), 0)
                self.face((a[j], b[k], b[j]), ((u0, la), (u1, lb), (u0, lb)), 0)
        for ring, i, flip in ((rings[0][0], 0, True), (rings[-1][0], len(path) - 1, False)):
            centre = self.vertex(path[i], path[i] - path[1 if flip else -2], winds[i])
            for j in range(sides):
                k = (j + 1) % sides
                ids = (centre, ring[k], ring[j]) if flip else (centre, ring[j], ring[k])
                self.face(ids, ((0.5, 0.5), (0.0, 0.0), (1.0, 0.0)), 0)

    def card(self, base, along, across, length, width, sag, crown, wind, segments=3):
        """One bent leaf or needle card. Normals point out of the crown, not off the card."""
        rows = []
        for i in range(segments + 1):
            t = i / segments
            centre = base + along * length * t - np.array([0, 0, sag * length * t * t])
            half = width / 2 * (1.0 if 0 < i < segments else 0.8)
            row = []
            for s in (-1, 1):
                p = centre + across * half * s
                outward = p - crown + np.array([0, 0, 0.35 * np.linalg.norm(p - crown)])
                row.append((self.vertex(p, outward, wind + (1 - wind) * t), ((s + 1) / 2, t)))
            rows.append(row)
        for (a, b), (c, d) in zip(rows, rows[1:]):
            self.face((a[0], b[0], d[0]), (a[1], b[1], d[1]), 1)
            self.face((a[0], d[0], c[0]), (a[1], d[1], c[1]), 1)


def _branch_path(start, heading, pitch, length, curl, segments, rng):
    points = [start]
    step = length / segments
    for i in range(segments):
        angle = pitch + curl * (i + 1) / segments
        direction = np.array([math.cos(heading) * math.cos(angle), math.sin(heading) * math.cos(angle),
                              math.sin(angle)])
        points.append(points[-1] + direction * step)
        heading += rng.normal(0, 0.12)
    return points


def build_foliage_family(spec, seed):
    """Tree or shrub variants: tapered branching wood plus bent alpha-masked leaf cards.

    Cross-section is conserved at every fork (pipe model). Wind weight runs from
    0 at the trunk base to 1 at the leaf tips. ``material_index`` 0 is bark, 1 leaf.
    """
    fields(spec, ('id', 'count', 'habit', 'height_m', 'trunk_radius_m', 'bark_material', 'leaf_material'),
           ('branches', 'twigs', 'leaf_size_m', 'cards_per_tip', 'leaf_sag', 'crown_base'), 'foliage family')
    name = identifier(spec['id'])
    count = integer(spec['count'], 1, 8, 'foliage variants')
    habit = spec['habit']
    require(habit in ('broadleaf', 'conifer', 'shrub'), 'Habit is broadleaf, conifer or shrub')
    height = float(number(spec['height_m'], 0.2, 80, 'height_m'))
    trunk = float(number(spec['trunk_radius_m'], 0.005, height / 6, 'trunk_radius_m'))
    branches = integer(spec.get('branches', {'conifer': 30, 'broadleaf': 15, 'shrub': 12}[habit]), 3, 48, 'branches')
    twigs = integer(spec.get('twigs', 3), 0, 6, 'twigs')
    leaf = float(number(spec.get('leaf_size_m', height * {'conifer': 0.11, 'broadleaf': 0.13, 'shrub': 0.22}[habit]),
                        0.02, 4, 'leaf_size_m'))
    cards = integer(spec.get('cards_per_tip', 5), 2, 10, 'cards_per_tip')
    sag = float(number(spec.get('leaf_sag', 0.3), 0.0, 1.0, 'leaf_sag'))
    base_fraction = float(number(spec.get('crown_base', {'broadleaf': 0.4, 'conifer': 0.18, 'shrub': 0.05}[habit]),
                                 0.0, 0.8, 'crown_base'))
    materials = [identifier(spec['bark_material']), identifier(spec['leaf_material'])]
    family = []
    for variant in range(count):
        rng = np.random.default_rng([_seed(seed), variant, 0x4C454146])
        plant = _Plant()
        tall = height * rng.uniform(0.86, 1.1)
        lean = rng.normal(0, 0.025 if habit == 'conifer' else 0.06, 2)
        steps = 10
        spine = [np.array([lean[0] * tall * (i / steps)**2, lean[1] * tall * (i / steps)**2,
                           tall * (0.9 if habit == 'broadleaf' else 1.0) * i / steps]) for i in range(steps + 1)]
        forks = sorted(base_fraction + (0.96 - base_fraction) * (i + rng.random() * 0.6) / branches
                       for i in range(branches))
        lengths = []
        for f in forks:
            span = (f - base_fraction) / max(1 - base_fraction, 1e-6)
            reach = {'conifer': 0.34 * (1 - span) + 0.06, 'broadleaf': 0.30 * math.sin(math.pi * (0.18 + 0.7 * span)),
                     'shrub': 0.55 * (1 - 0.35 * span)}[habit]
            lengths.append(tall * reach * rng.uniform(0.82, 1.15))
        # Pipe model: the trunk's area is shared out to the branches in proportion to length.
        area = trunk * trunk
        shares = [0.82 * area * v / sum(lengths) for v in lengths]

        def trunk_radius(fraction):
            used = sum(a for f, a in zip(forks, shares) if f < fraction)
            tip = 1 - 0.5 * _smooth((fraction - 0.85) / 0.15)
            return max(math.sqrt(max(area - used, 0.0)) * float(tip), trunk * 0.08)

        fractions = [i / steps for i in range(steps + 1)]
        plant.limb(spine, [trunk_radius(f) * (1 + 0.45 * math.exp(-f * 22)) for f in fractions],
                   [0.3 * f * f for f in fractions], 9)
        crown = np.array([spine[-1][0] * 0.5, spine[-1][1] * 0.5, tall * (base_fraction + 1) / 2])
        heading = rng.random() * 2 * math.pi
        for index, (fraction, length, share) in enumerate(zip(forks, lengths, shares)):
            heading += 2.39996 + rng.normal(0, 0.2)          # golden angle keeps the crown even
            at = min(int(fraction * steps), steps - 1)
            start = spine[at] + (spine[at + 1] - spine[at]) * (fraction * steps - at)
            pitch = {'conifer': -0.12, 'broadleaf': 0.45 + 0.6 * fraction, 'shrub': 0.9}[habit] + rng.normal(0, 0.1)
            path = _branch_path(start, heading, pitch, length,
                                {'conifer': 0.35, 'broadleaf': -0.25, 'shrub': -0.5}[habit], 5, rng)
            radius = math.sqrt(share)
            start_wind = 0.3 * fraction * fraction
            radii = [radius * (1 - 0.72 * i / 5) for i in range(6)]
            winds = [start_wind + (0.62 - start_wind) * i / 5 for i in range(6)]
            plant.limb(path, radii, winds, 6)
            # Leaf clusters: a full one at the tip, lighter ones along the outer wood so crowns read as mass.
            along_wood = range(1, 5) if habit == 'conifer' else range(3, 5)
            tips = [(path[-1], path[-1] - path[-2], winds[-1], cards)]
            tips += [(path[k], path[k] - path[k - 1], winds[k], (cards + 1) // 2) for k in along_wood]
            for twig in range(twigs):
                k = 1 + int((twig + 0.5) / twigs * 4)
                side = heading + (1 if twig % 2 else -1) * rng.uniform(0.7, 1.2)
                small = _branch_path(path[k], side, pitch * 0.6 + rng.normal(0, 0.2), length * rng.uniform(0.22, 0.38),
                                     -0.15, 3, rng)
                thin = radii[k] * math.sqrt(0.45 / max(twigs, 1))
                plant.limb(small, [thin * (1 - 0.6 * i / 3) for i in range(4)],
                           [winds[k] + (0.68 - winds[k]) * i / 3 for i in range(4)], 4)
                tips.append((small[-1], small[-1] - small[-2], 0.68, cards))
                tips.append((small[2], small[2] - small[1], 0.64, (cards + 1) // 2))
            if index == len(forks) - 1:                       # close the crown over the leading shoot
                up = spine[-1] - spine[-2]
                tips += [(spine[-1], up, 0.62, cards * 2), (spine[-2] + up * 0.3, up, 0.5, cards)]
            for tip, direction, wind, amount in tips:
                direction = direction / np.linalg.norm(direction)
                for c in range(amount):
                    spin = 2 * math.pi * c / amount + rng.random()
                    lift = rng.uniform(-0.5, 0.7) if habit != 'conifer' else rng.uniform(-0.35, 0.15)
                    out = np.array([math.cos(spin) * math.cos(lift), math.sin(spin) * math.cos(lift), math.sin(lift)])
                    along = out + direction * (0.9 if habit != 'conifer' else 1.6)
                    along /= np.linalg.norm(along)
                    across = np.cross(along, (0.0, 0.0, 1.0))
                    if np.linalg.norm(across) < 1e-6:
                        across = np.array([1.0, 0.0, 0.0])
                    across /= np.linalg.norm(across)
                    size = leaf * rng.uniform(0.75, 1.2)
                    plant.card(tip - along * size * 0.2, along, across, size,
                               size * (0.55 if habit == 'conifer' else 0.8), sag, crown, wind)
        low = min(v[2] for v in plant.vertices)
        family.append({'id': f'{name}_{variant}', 'kind': 'mesh', 'layer': 'W0', 'role': 'foliage', 'habit': habit,
                       'variant': variant, 'material': materials[0], 'materials': materials,
                       'walkable': False, 'collide': False, 'base_z_m': round(low, 6),
                       'vertices': plant.vertices, 'triangles': plant.triangles, 'uvs': plant.uvs,
                       'material_index': plant.slot, 'normals': plant.normals,
                       'attributes': {'wind_weight': plant.wind},
                       'trunk': {'height_m': round(float(spine[-1][2]), 4), 'radius_m': trunk}})
    return family


def leaf_alpha(habit, seed, size=256):
    """(size, size, 4) float32 RGBA card texture: a sprig of leaves or needles on a stem, v up."""
    require(habit in ('broadleaf', 'conifer', 'shrub'), 'Habit is broadleaf, conifer or shrub')
    size = integer(size, 32, 2048, 'texture size')
    rng = np.random.default_rng([_seed(seed), 0x544558])
    v, u = np.mgrid[0:size, 0:size] / (size - 1.0)
    image = np.zeros((size, size, 4), np.float32)

    def blade(cx, cy, angle, long, wide, shade):
        c, s = math.cos(angle), math.sin(angle)
        along = ((u - cx) * c + (v - cy) * s) / long
        across = (-(u - cx) * s + (v - cy) * c) / wide
        half = np.clip(1 - (2 * along - 1)**2, 0, None)**0.75
        inside = (along >= 0) & (along <= 1) & (np.abs(across) <= half / 2)
        vein = 1 - 0.18 * np.exp(-(across * 18)**2)
        image[inside] = 0
        image[inside, 0] = 0.55 * shade * vein[inside]
        image[inside, 1] = shade * vein[inside]
        image[inside, 2] = 0.38 * shade * vein[inside]
        image[inside, 3] = 1

    stem = (np.abs(u - 0.5) < 0.008 + 0.01 * (1 - v)) & (v < 0.9)
    image[stem] = (0.16, 0.11, 0.06, 1)
    if habit == 'conifer':
        for k in range(70):
            y = 0.03 + 0.9 * k / 70
            side = 1 if k % 2 else -1
            blade(0.5, y, math.pi / 2 - side * rng.uniform(0.75, 1.15), rng.uniform(0.22, 0.4) * (1 - 0.4 * y), 0.035,
                  rng.uniform(0.22, 0.36))
    else:
        for k in range(15):
            y = 0.06 + 0.68 * k / 15
            side = 1 if k % 2 else -1
            blade(0.5, y, math.pi / 2 - side * rng.uniform(0.6, 1.2), rng.uniform(0.24, 0.36), rng.uniform(0.14, 0.2),
                  rng.uniform(0.3, 0.55))
        blade(0.5, 0.7, math.pi / 2, 0.28, 0.17, 0.5)
    # Keep the card border clear so mip-mapping never produces a visible rectangle.
    image[(u < 0.01) | (u > 0.99) | (v > 0.99)] = 0
    return image


# ---- W5 weathering ---------------------------------------------------------
DECAL_OFFSET_M = 0.002
DECAL_KINDS = ('wall_base', 'floor_stain', 'terrain_patch')
MASK_LIMITS = {'ao_dist_m': (0.0, 10.0, 0.6), 'cavity_strength': (0.0, 1.0, 0.45),
               'slope_dust_deg': (0.0, 90.0, 25.0), 'height_damp_m': (0.0, 20.0, 0.45),
               'puddle_level_m': (-10_000.0, 10_000.0, -10_000.0), 'roughness_delta': (-0.6, 0.6, 0.12)}


def _clip(polygon, limit, axis, sign):
    """Sutherland-Hodgman against one side of an axis-aligned window in (u, v)."""
    out = []
    for i, a in enumerate(polygon):
        b = polygon[(i + 1) % len(polygon)]
        da, db = limit - sign * a[axis], limit - sign * b[axis]
        if da >= 0:
            out.append(a)
        if da * db < 0:
            out.append(a + (b - a) * (da / (da - db)))
    return out


def conform_card(triangles, normals, centre, u_axis, v_axis, half_u, half_v, lift=DECAL_OFFSET_M):
    """Cut the window out of real triangles and lift the pieces ``lift`` metres along each face.

    Because every piece lies on the triangle it came from, a decal can never
    float over an opening or sink through a crease in the terrain.
    """
    vertices, index, faces, uvs, area = [], {}, [], [], 0.0
    plane = np.cross(u_axis, v_axis)
    for tri, normal in zip(triangles, normals):
        local = np.stack([(tri - centre) @ u_axis, (tri - centre) @ v_axis, (tri - centre) @ plane], 1)
        polygon = list(local)
        for limit, axis, sign in ((half_u, 0, 1), (half_u, 0, -1), (half_v, 1, 1), (half_v, 1, -1)):
            polygon = _clip(polygon, limit, axis, sign)
            if not polygon:
                break
        if len(polygon) < 3:
            continue
        ids, coords = [], []
        for p in polygon:
            world = centre + u_axis * p[0] + v_axis * p[1] + plane * p[2] + normal * lift
            key = tuple(np.round(world, 5))
            if key not in index:
                index[key] = len(vertices)
                vertices.append(_round([world])[0])
            ids.append(index[key])
            coords.append([round(float(p[0] / (2 * half_u) + 0.5), 6), round(float(p[1] / (2 * half_v) + 0.5), 6)])
        for i in range(1, len(ids) - 1):
            a, b, c = polygon[0], polygon[i], polygon[i + 1]
            piece = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2
            if piece < 1e-8 or len({ids[0], ids[i], ids[i + 1]}) < 3:
                continue
            area += piece
            faces.append([ids[0], ids[i], ids[i + 1]])
            uvs.append([coords[0], coords[i], coords[i + 1]])
    return vertices, faces, uvs, area


def _surfaces(meshes, keep):
    tris, roles = [], []
    for mesh in meshes:
        if not keep(mesh):
            continue
        v = np.asarray(mesh['vertices'], float)
        for f in mesh['triangles']:
            tris.append(v[f])
            roles.append(mesh.get('id', 'mesh'))
    if not tris:
        return np.zeros((0, 3, 3)), np.zeros((0, 3)), []
    tris = np.array(tris)
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normals, axis=1)
    good = length > 1e-10
    return tris[good], normals[good] / length[good, None], [r for r, ok in zip(roles, good) if ok]


def _wall_base(rule, tris, normals, rng):
    width, high = rule['size_m']
    vertical = np.flatnonzero(np.abs(normals[:, 2]) < 0.05)
    if not len(vertical):
        return
    area = np.linalg.norm(np.cross(tris[vertical, 1] - tris[vertical, 0], tris[vertical, 2] - tris[vertical, 0]), axis=1)
    for _ in range(rule['count'] * 8):
        k = vertical[rng.choice(len(vertical), p=area / area.sum())]
        normal = np.array([normals[k, 0], normals[k, 1], 0.0])
        normal /= np.linalg.norm(normal)
        base = tris[k][:, 2].min()
        weights = rng.dirichlet((1, 1, 1))
        point = weights @ tris[k]
        u_axis = np.cross((0.0, 0.0, 1.0), normal)
        centre = np.array([point[0], point[1], base + high / 2])
        coplanar = ((normals @ normal > 0.999) & (np.abs((tris[:, 0] - tris[k][0]) @ normal) < 1e-4)
                    & (np.abs((tris.mean(1) - centre) @ u_axis) < width + 30))
        yield (tris[coplanar], normals[coplanar], centre, u_axis, np.array((0.0, 0.0, 1.0)), width, high)


def _ground(rule, tris, normals, rng):
    width, deep = rule['size_m']
    up = np.flatnonzero(normals[:, 2] > 0.7)
    if not len(up):
        return
    cross = np.cross(tris[up, 1] - tris[up, 0], tris[up, 2] - tris[up, 0])
    area = np.abs(cross[:, 2])
    low, high = tris[up].min(1), tris[up].max(1)
    for _ in range(rule['count'] * 8):
        k = up[rng.choice(len(up), p=area / area.sum())]
        centre = rng.dirichlet((1, 1, 1)) @ tris[k]
        yaw = rng.random() * 2 * math.pi
        u_axis = np.array([math.cos(yaw), math.sin(yaw), 0.0])
        v_axis = np.array([-math.sin(yaw), math.cos(yaw), 0.0])
        reach = math.hypot(width, deep) / 2
        step = 0.6 if rule['kind'] == 'terrain_patch' else 0.02
        near = ((low[:, 0] <= centre[0] + reach) & (high[:, 0] >= centre[0] - reach)
                & (low[:, 1] <= centre[1] + reach) & (high[:, 1] >= centre[1] - reach)
                & (low[:, 2] <= centre[2] + step) & (high[:, 2] >= centre[2] - step))
        yield (tris[up[near]], normals[up[near]], centre, u_axis, v_axis, width, deep)


def build_weathering_spec(spec, field_=None, shell=None, kit_instances=(), seed=0):
    """W5: world-space shader masks plus thin decal cards lifted exactly 2 mm off real surfaces.

    Source meshes are only read, so instanced kit meshes stay shared. A card is
    kept when at least ``min_cover`` of its window lands on solid surface.
    """
    fields(spec, ('masks', 'decals'), label='weathering spec')
    given = fields(spec['masks'], (), tuple(MASK_LIMITS), 'weathering masks')
    masks = {key: float(number(given.get(key, default), low, high, key))
             for key, (low, high, default) in MASK_LIMITS.items()}
    require(isinstance(spec['decals'], list) and len(spec['decals']) <= 64, 'Give up to 64 decal rules')
    objects = list(shell['objects']) if shell else []
    objects += list(kit_instances)
    walls = _surfaces(objects, lambda m: m.get('role', 'wall') in ('wall', 'pier', 'sill', 'header'))
    floors = _surfaces(objects, lambda m: m.get('walkable', False) and m.get('role') != 'stair')
    ground = _surfaces([field_.mesh()] if field_ is not None else [], lambda m: True)
    decals, seen, total = [], set(), 0
    for raw in spec['decals']:
        fields(raw, ('id', 'kind', 'material', 'size_m', 'count'), ('min_cover',), 'decal rule')
        name = identifier(raw['id'])
        require(name not in seen, f'Duplicate decal rule {name}')
        seen.add(name)
        require(raw['kind'] in DECAL_KINDS, f'Decal kind is one of {DECAL_KINDS}')
        rule = {'kind': raw['kind'], 'size_m': vector(raw['size_m'], 2, 0.02, 20, 'decal size_m'),
                'count': integer(raw['count'], 1, 512, 'decal count')}
        total += rule['count']
        require(total <= 1024, 'Decal budget is 1024 cards')
        cover = float(number(raw.get('min_cover', 0.6), 0.05, 1.0, 'min_cover'))
        material = identifier(raw['material'])
        rng = np.random.default_rng([_seed(seed), int.from_bytes(hashlib.sha256(name.encode()).digest()[:4], 'big')])
        source = walls if rule['kind'] == 'wall_base' else floors if rule['kind'] == 'floor_stain' else ground
        maker = _wall_base if rule['kind'] == 'wall_base' else _ground
        placed, centres = 0, []
        for tris, normals, centre, u_axis, v_axis, width, high in maker(rule, source[0], source[1], rng):
            if any(np.linalg.norm(centre - other) < 0.6 * width for other in centres):
                continue
            vertices, faces, uvs, area = conform_card(tris, normals, centre, u_axis, v_axis, width / 2, high / 2)
            if area < cover * width * high:
                continue
            decals.append({'id': f'{name}_{placed:03d}', 'kind': 'mesh', 'layer': 'W5', 'role': 'decal',
                           'material': material, 'walkable': False, 'collide': False, 'visible_shadow': False,
                           'offset_m': DECAL_OFFSET_M, 'decal_kind': rule['kind'], 'vertices': vertices, 'triangles': faces, 'uvs': uvs})
            centres.append(centre)
            placed += 1
            if placed == rule['count']:
                break
    return {'schema': 'weathering/v1', 'masks': masks, 'decals': decals}


# ---- W6 vistas, sky and mist -------------------------------------------------
SKY_KINDS = {'single_scattering': ('sun_elevation_deg', 'sun_azimuth_deg', 'strength'),
             'multiple_scattering': ('sun_elevation_deg', 'sun_azimuth_deg', 'strength'),
             'hdri': ('path', 'sha256', 'rotation_deg', 'strength'),
             'stylized_gradient': ('horizon', 'zenith', 'strength')}
VISTA_KINDS = ('ridge', 'skyline', 'treeline')


def _sky(raw):
    require(isinstance(raw, dict) and raw.get('kind') in SKY_KINDS,
            f'Sky kind is one of {tuple(SKY_KINDS)} (Nishita was removed in Blender 5)')
    fields(raw, ('kind',), SKY_KINDS[raw['kind']], 'sky')
    sky = {'kind': raw['kind'], 'strength': float(number(raw.get('strength', 1.0), 0.0, 100, 'sky strength'))}
    if raw['kind'].endswith('scattering'):
        sky['sun_elevation_deg'] = float(number(raw.get('sun_elevation_deg', 35), -10, 90, 'sun_elevation_deg'))
        sky['sun_azimuth_deg'] = float(number(raw.get('sun_azimuth_deg', 135), -360, 360, 'sun_azimuth_deg'))
    elif raw['kind'] == 'hdri':
        name = text(raw.get('path'), 'hdri path', 512)
        require(not Path(name).is_absolute() and '..' not in Path(name).parts, 'HDRI path must stay in the project')
        sha = raw.get('sha256', '')
        require(isinstance(sha, str) and len(sha) == 64, 'HDRI needs its SHA-256')
        sky.update(path=name, sha256=sha, rotation_deg=float(number(raw.get('rotation_deg', 0), -360, 360, 'rotation')))
    else:
        for key, default in (('horizon', '#c9d6e2'), ('zenith', '#4d7ab8')):
            value = raw.get(key, default)
            color(value)
            sky[key] = value
    return sky


def _ring_heights(rng, segments, low, high, roughness):
    total = np.zeros(segments)
    angle = np.arange(segments) / segments * 2 * math.pi
    weight = 0.0
    for harmonic in (3, 5, 9, 17, 31):
        amplitude = roughness**math.log2(harmonic / 3 + 1)
        total += amplitude * np.sin(angle * harmonic + rng.random() * 2 * math.pi)
        weight += amplitude
    return low + (high - low) * (total / weight + 1) / 2


def _silhouette(kind, centre, radius, segments, heights, depth, base):
    """A closed-profile ring (inner foot, crest, outer foot) seen from inside."""
    vertices, faces = [], []
    for i in range(segments):
        a = 2 * math.pi * i / segments
        out = np.array([math.cos(a), math.sin(a), 0.0])
        for r, z in ((radius, base), (radius + depth * 0.45, base + heights[i]), (radius + depth, base)):
            vertices.append(centre + out * r + np.array([0.0, 0.0, z]))
    for i in range(segments):
        a, b = i * 3, (i + 1) % segments * 3
        for low, high in ((0, 1), (1, 2)):
            faces += [[a + low, a + high, b + high], [a + low, b + high, b + low]]
    return _round(vertices), faces


def _apron(field_, centre, first, far, base, material):
    """Ground from the exact terrain edge out to the horizon rings, so no void shows below them."""
    rows, cols = field_.shape
    x, y = field_.nodes_xy()
    # The terrain's boundary nodes, counter-clockwise from the south-west corner.
    edge = ([(0, i) for i in range(cols - 1)] + [(j, cols - 1) for j in range(rows - 1)]
            + [(rows - 1, i) for i in range(cols - 1, 0, -1)] + [(j, 0) for j in range(rows - 1, 0, -1)])
    inner = np.array([[x[j, i], y[j, i], field_.heights[j, i]] for j, i in edge], float)
    away = inner[:, :2] - centre[:2]
    reach = np.linalg.norm(away, axis=1)
    require(reach.min() > 1e-6, 'The playable centre must lie inside the terrain')
    away /= reach[:, None]
    first = max(first, float(reach.max()) + 2.0)
    loops = [inner]
    for radius, drop in ((first, 0.0), (max(far, first) + 2.0, 0.05)):
        loops.append(np.column_stack([centre[:2] + away * radius, np.full(len(inner), base - drop)]))
    vertices = _round(np.concatenate(loops))
    n, faces = len(inner), []
    for ring in range(len(loops) - 1):
        for i in range(n):
            a, b = ring * n + i, ring * n + (i + 1) % n
            faces += [[a, a + n, b + n], [a, b + n, b]]
    return {'id': 'ground_apron', 'kind': 'mesh', 'layer': 'W6', 'role': 'vista', 'vista_kind': 'apron',
            'material': material, 'walkable': False, 'collide': False, 'vertices': vertices, 'triangles': faces,
            'uvs': [[[round(vertices[k][0] / 4, 6), round(vertices[k][1] / 4, 6)] for k in t] for t in faces]}


def build_vista_layer(spec, seed=0, terrain=None):
    """W6: horizon silhouettes outside the playable bounds, a sky descriptor and bounded mist.

    With a terrain field, a ground apron joins its edge to the silhouettes
    (``ground_material`` chooses its material; the terrain's by default).
    """
    fields(spec, ('playable_bounds_m', 'rings', 'sky'), ('mist', 'base_z_m', 'ground_material'), 'vista spec')
    x0, y0, x1, y1 = vector(spec['playable_bounds_m'], 4, -1e6, 1e6, 'playable_bounds_m')
    require(x1 > x0 and y1 > y0, 'playable_bounds_m is reversed')
    centre = np.array([(x0 + x1) / 2, (y0 + y1) / 2, 0.0])
    inner = math.hypot(x1 - x0, y1 - y0) / 2
    base = float(number(spec.get('base_z_m', 0.0), -10_000, 10_000, 'base_z_m'))
    require(isinstance(spec['rings'], list) and len(spec['rings']) <= 6, 'Give up to 6 vista rings')
    objects, seen = [], set()
    for index, raw in enumerate(spec['rings']):
        fields(raw, ('id', 'kind', 'distance_m', 'height_m', 'material'), ('segments', 'roughness'), 'vista ring')
        name = identifier(raw['id'])
        require(name not in seen, f'Duplicate vista ring {name}')
        seen.add(name)
        kind = raw['kind']
        require(kind in VISTA_KINDS, f'Vista kind is one of {VISTA_KINDS}')
        distance = float(number(raw['distance_m'], 5, 20_000, 'distance_m'))
        low, high = vector(raw['height_m'], 2, 0.5, 5000, 'height_m')
        require(low <= high, 'height_m is reversed')
        segments = integer(raw.get('segments', 144), 24, 720, 'segments')
        roughness = float(number(raw.get('roughness', 0.55), 0.1, 0.9, 'roughness'))
        material = identifier(raw['material'])
        rng = np.random.default_rng([_seed(seed), index, 0x56495354])
        radius = inner + distance
        if kind == 'skyline':
            vertices, faces = [], []
            a = 0.0
            while a < 2 * math.pi - 1e-6:
                wide = min(rng.uniform(0.6, 1.8) * 2 * math.pi / segments * 2, 2 * math.pi - a)
                gap = wide * 0.12
                mid = a + wide / 2
                out = np.array([math.cos(mid), math.sin(mid), 0.0])
                side = np.array([-math.sin(mid), math.cos(mid), 0.0])
                width = radius * max(wide - gap, wide * 0.5)
                tall = low + (high - low) * rng.random()**1.8
                thick = max(width * rng.uniform(0.4, 0.8), 2.0)
                box = solids.box((0, 0, 0), (thick, width, tall))
                start = len(vertices)
                origin = centre + out * (radius + thick / 2) + np.array([0, 0, base + tall / 2])
                vertices += _round([origin + out * p[0] + side * p[1] + np.array([0, 0, p[2]]) for p in box['vertices']])
                faces += [[start + i for i in t] for t in box['triangles']]
                a += wide
        else:
            heights = _ring_heights(rng, segments, low, high, roughness)
            if kind == 'treeline':
                heights = heights * (0.72 + 0.28 * rng.random(segments))
                heights[1::2] *= 0.82
            depth = max(high * (2.2 if kind == 'ridge' else 0.5), 2.0)
            vertices, faces = _silhouette(kind, centre, radius, segments, heights, depth, base)
        objects.append({'id': name, 'kind': 'mesh', 'layer': 'W6', 'role': 'vista', 'vista_kind': kind,
                        'material': material, 'walkable': False, 'collide': False, 'vertices': vertices,
                        'triangles': faces, 'uvs': _corner_uvs(vertices, faces, [max(high, 1.0)] * 2)})
    mist = None
    if 'mist' in spec:
        m = fields(spec['mist'], ('start_m', 'depth_m', 'extinction'), ('falloff', 'height_m'), 'mist')
        mist = {'start_m': float(number(m['start_m'], 0, 20_000, 'start_m')),
                'depth_m': float(number(m['depth_m'], 1, 50_000, 'depth_m')),
                'extinction': float(number(m['extinction'], 0, 1, 'extinction')),
                'falloff': m.get('falloff', 'quadratic'),
                'height_m': float(number(m.get('height_m', 0), 0, 5000, 'mist height_m'))}
        require(mist['falloff'] in ('linear', 'quadratic', 'inverse_quadratic'), 'Unknown mist falloff')
    far = max([0.0] + [max(math.hypot(v[0] - centre[0], v[1] - centre[1]) for v in o['vertices']) for o in objects])
    if terrain is not None and spec['rings']:
        first = inner + min(float(r['distance_m']) for r in spec['rings'])
        objects.append(_apron(terrain, centre, first, far, base,
                              identifier(spec.get('ground_material', 'terrain'))))
    return {'schema': 'vista/v1', 'objects': objects, 'sky': _sky(spec['sky']), 'mist': mist,
            'inner_radius_m': round(inner, 4), 'far_radius_m': round(far, 4)}
