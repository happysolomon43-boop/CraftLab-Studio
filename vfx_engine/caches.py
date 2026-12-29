"""``vfx-cache/v1``: per-frame ``.vdb``/``.abc`` files pinned by SHA-256, and their energy curve.

Pinning and verification are plain Python. Baking, decoding and collider hashing
need Blender and import nothing from it until called.

Each frame records two digests. ``sha256`` is over the file bytes, so any change
on disk is caught anywhere. ``data_sha256`` is over the decoded voxels or
vertices, so two bakes can be compared even though Alembic and OpenVDB headers
differ between identical runs.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import numpy as np

from studio_core.io import (IntegrityError, SchemaError, canonical_json_bytes, read_json_strict, sha256_file,
                            write_json_atomic)
from studio_core.types import need, parse_fps
from vfx_engine.recipe import (ID_RE, SIMULATED_BUILDERS, VFXGraph, canonical, compile_scene_effect, effect_record, uncached_layers)

CACHE_SCHEMA = 'vfx-cache/v1'
TRACK_SCHEMA = 'scalar-track/v1'
RESIDUE_SCHEMA = 'mesh-residue/v1'          # the document state-delta residues are applied from
MANIFEST_NAME = 'manifest.json'
SOLVERS = ('mantaflow', 'geonodes_sim', 'bullet_fracture', 'pbd_cloth', 'alembic_deform')
MAGIC = {'vdb': (b' BDV\x00\x00\x00\x00',), 'abc': (b'Ogawa', b'\x89HDF')}
RESIDUE_FORMATS = ('json', 'abc')
ERROR_CODES = ('MISSING_FRAME', 'HASH_MISMATCH', 'PATH_ESCAPE', 'COLLIDER_DRIFT', 'CLOCK_MISMATCH',
               'BLENDER_MINOR_MISMATCH', 'INVALID_MANIFEST')
MAX_FRAMES = 3600
MAX_FRAME_BYTES = 256 * 1024 * 1024
MAX_CACHE_BYTES = 4 * 1024 * 1024 * 1024
MAX_GRID_VOXELS = 512 ** 3
MAX_RESOLUTION = 1024
# Emission grids in order of preference; a cache with none is measured by density.
EMISSION_GRIDS = ('flame', 'flames', 'emission', 'temperature', 'heat')
POSITION_QUANTUM_M = 1e-5


class CacheVerificationError(IntegrityError):
    """A cache that cannot be trusted. ``code`` is one of :data:`ERROR_CODES`."""

    def __init__(self, code, message):
        super().__init__(f'{code}: {message}', code=code)


def _check(condition, code, message):
    if not condition:
        raise CacheVerificationError(code, message)


# ---- paths -----------------------------------------------------------------------
def _inside(base: Path, rel) -> Path:
    """``base/rel``, refusing anything that could leave ``base`` or go through a link."""
    _check(isinstance(rel, str) and rel and '\\' not in rel and '\0' not in rel and ':' not in rel,
           'PATH_ESCAPE', f'not a relative POSIX path: {rel!r}')
    pure = PurePosixPath(rel)
    _check(not pure.is_absolute() and '..' not in pure.parts, 'PATH_ESCAPE', f'path leaves the cache: {rel}')
    path = base
    for part in pure.parts:
        path = path / part
        _check(not path.is_symlink(), 'PATH_ESCAPE', f'cache paths cannot contain links: {rel}')
    return path


def _kind_of(path: Path) -> str | None:
    with path.open('rb') as handle:
        head = handle.read(8)
    return next((kind for kind, signatures in MAGIC.items() if head.startswith(signatures)), None)


# ---- manifest --------------------------------------------------------------------
_REQUIRED = ('schema', 'graph_sha256', 'node_id', 'blender_version', 'solver_kind', 'resolution', 'substeps',
             'seed', 'collider_hashes', 'frame_range', 'fps_rational', 'frames')
_OPTIONAL = ('residue_ref', 'domain_bounds_m')
_HEX = re.compile(r'[0-9a-f]{64}\Z')


def _digest(value):
    """A bare 64-hex digest; ``sha256:`` prefixes are accepted."""
    return value.removeprefix('sha256:') if isinstance(value, str) else value


def _validate(data):
    def bad(condition, message):
        _check(condition, 'INVALID_MANIFEST', message)

    bad(isinstance(data, dict) and set(_REQUIRED) <= set(data) <= set(_REQUIRED + _OPTIONAL),
        'fields differ from ' + CACHE_SCHEMA)
    bad(data['schema'] == CACHE_SCHEMA, f'expected {CACHE_SCHEMA}')
    bad(_HEX.match(str(data['graph_sha256'])), 'graph_sha256 is a sha256')
    bad(isinstance(data['node_id'], str) and ID_RE.match(data['node_id']), 'node_id')
    bad(isinstance(data['blender_version'], str) and re.match(r'\d+\.\d+', data['blender_version']),
        'blender_version is major.minor[.patch]')
    bad(data['solver_kind'] in SOLVERS, f'solver_kind is one of {", ".join(SOLVERS)}')
    resolution = data['resolution']
    bad(resolution is None or (isinstance(resolution, list) and len(resolution) == 3
                               and all(type(v) is int and 0 < v <= MAX_RESOLUTION for v in resolution)),
        'resolution is null or three positive integers')
    bad(type(data['substeps']) is int and 1 <= data['substeps'] <= 100, 'substeps is 1..100')
    bad(type(data['seed']) is int and 0 <= data['seed'] < 2 ** 32, 'seed')
    colliders = data['collider_hashes']
    bad(isinstance(colliders, dict) and all(isinstance(k, str) and _HEX.match(str(_digest(v)))
                                            for k, v in colliders.items()), 'collider_hashes')
    span = data['frame_range']
    bad(isinstance(span, list) and len(span) == 2 and all(type(v) is int for v in span)
        and 0 <= span[0] < span[1] and span[1] - span[0] <= MAX_FRAMES, 'frame_range is half-open [start, end)')
    rate = data['fps_rational']
    bad(isinstance(rate, list) and len(rate) == 2 and all(type(v) is int and v > 0 for v in rate), 'fps_rational')
    frames = data['frames']
    bad(isinstance(frames, dict), 'frames maps frame numbers to files')
    wanted = {str(i) for i in range(*span)}
    bad(set(frames) <= wanted, 'frames holds numbers outside frame_range')
    missing = sorted(wanted - set(frames), key=int)
    _check(not missing, 'MISSING_FRAME', f'manifest lists no file for frames {missing[:5]}')
    for number, entry in frames.items():
        bad(isinstance(entry, dict) and set(entry) == {'rel_path', 'sha256', 'data_sha256', 'bytes', 'format'},
            f'frame {number} entry')
        bad(entry['format'] in MAGIC and _HEX.match(str(entry['sha256'])), f'frame {number} format or sha256')
        bad(entry['data_sha256'] is None or _HEX.match(str(entry['data_sha256'])), f'frame {number} data_sha256')
        bad(type(entry['bytes']) is int and 0 < entry['bytes'] <= MAX_FRAME_BYTES, f'frame {number} bytes')
    residue = data.get('residue_ref')
    if residue is not None:
        bad(isinstance(residue, dict) and set(residue) == {'id', 'kind', 'artifact_uri', 'sha256', 'format'},
            'residue_ref fields')
        bad(residue['format'] in RESIDUE_FORMATS and _HEX.match(str(residue['sha256'])), 'residue_ref digest')
    bounds = data.get('domain_bounds_m')
    if bounds is not None:
        bad(isinstance(bounds, list) and len(bounds) == 2 and all(
            isinstance(row, list) and len(row) == 3 and all(math.isfinite(v) for v in row) for row in bounds)
            and all(a < b for a, b in zip(*bounds)), 'domain_bounds_m is [[min], [max]] in metres')
    return data


@dataclass(frozen=True)
class CacheManifest:
    data: dict = field(repr=False)
    base_dir: Path

    @classmethod
    def load(cls, path):
        path = Path(path)
        _check(path.is_file() and not path.is_symlink(), 'INVALID_MANIFEST', f'no manifest at {path}')
        try:
            data = read_json_strict(path)
        except SchemaError as exc:
            raise CacheVerificationError('INVALID_MANIFEST', str(exc)) from exc
        return cls(_validate(data), path.parent.resolve())

    def __getitem__(self, key):
        return self.data[key]

    @property
    def node_id(self):
        return self.data['node_id']

    @property
    def frame_numbers(self):
        return range(*self.data['frame_range'])

    @property
    def format(self):
        return self.data['frames'][str(self.data['frame_range'][0])]['format']

    @property
    def path(self) -> Path:
        return self.base_dir / MANIFEST_NAME

    @property
    def sha256(self) -> str:
        """Digest of the manifest content: what a publisher pins."""
        return hashlib.sha256(canonical_json_bytes(self.data)).hexdigest()

    def frame_path(self, frame: int) -> Path:
        entry = self.data['frames'].get(str(frame))
        _check(entry is not None, 'MISSING_FRAME', f'{self.node_id} has no frame {frame}')
        return _inside(self.base_dir, entry['rel_path'])

    def to_dict(self):
        return copy.deepcopy(self.data)


class CacheReport(dict):
    """Result of :func:`verify_cache`. ``report['ok']`` is true whenever one is returned."""


def _minor(version: str) -> str:
    return '.'.join(str(version).split('.')[:2])


def _verify_file(base, rel, size, sha, label):
    path = _inside(base, rel)
    _check(path.is_file(), 'MISSING_FRAME', f'{label} is missing: {rel}')
    _check(size is None or path.stat().st_size == size, 'HASH_MISMATCH', f'{label} changed size: {rel}')
    _check(sha256_file(path) == sha, 'HASH_MISMATCH', f'{label} no longer matches its SHA-256: {rel}')
    return path


def verify_cache(manifest_path, *, expected_collider_hashes=None, expected_graph=None, blender_version=None):
    """Fail closed unless every pinned file is present, unchanged and on the expected inputs.

    ``expected_graph`` (a :class:`~vfx_engine.recipe.VFXGraph`) checks clock, node
    window and graph hash. Inside Blender the running version is compared too.
    """
    manifest = CacheManifest.load(manifest_path)
    data, base = manifest.data, manifest.base_dir
    if expected_collider_hashes is not None:
        expected = {k: _digest(v) for k, v in expected_collider_hashes.items()}
        stored = {k: _digest(v) for k, v in data['collider_hashes'].items()}
        changed = sorted(k for k in set(expected) | set(stored) if expected.get(k) != stored.get(k))
        _check(not changed, 'COLLIDER_DRIFT', f'colliders differ from the bake: {changed[:5]}')
    if expected_graph is not None:
        clock = expected_graph['clock']
        _check([clock['fps_num'], clock['fps_den']] == data['fps_rational'], 'CLOCK_MISMATCH',
               f'cache runs at {data["fps_rational"]}, graph at {clock["fps_num"]}/{clock["fps_den"]}')
        node = expected_graph.node(data['node_id'])
        _check([node['start_frame'], node['end_frame']] == data['frame_range'], 'CLOCK_MISMATCH',
               f'cache covers {data["frame_range"]}, node runs [{node["start_frame"]}, {node["end_frame"]})')
        _check(expected_graph.sha256 == data['graph_sha256'], 'HASH_MISMATCH', 'the recipe changed since the bake')
    if blender_version is None and 'bpy' in sys.modules:
        running = getattr(getattr(sys.modules['bpy'], 'app', None), 'version_string', None)
        blender_version = running if isinstance(running, str) else None
    if blender_version is not None:
        _check(_minor(blender_version) == _minor(data['blender_version']), 'BLENDER_MINOR_MISMATCH',
               f'baked with Blender {data["blender_version"]}, running {blender_version}')
    total = 0
    for number in manifest.frame_numbers:
        entry = data['frames'][str(number)]
        path = _verify_file(base, entry['rel_path'], entry['bytes'], entry['sha256'], f'frame {number}')
        _check(_kind_of(path) == entry['format'], 'HASH_MISMATCH', f'frame {number} is not {entry["format"]}')
        total += entry['bytes']
    _check(total <= MAX_CACHE_BYTES, 'INVALID_MANIFEST', 'cache exceeds the total byte budget')
    residue = data.get('residue_ref')
    if residue is not None:
        _verify_file(base, residue['artifact_uri'], None, residue['sha256'], 'residue')
    return CacheReport(ok=True, node_id=data['node_id'], solver_kind=data['solver_kind'],
                       graph_sha256=data['graph_sha256'], frames=len(manifest.frame_numbers), bytes=total,
                       manifest_sha256=manifest.sha256)


# ---- pinning ---------------------------------------------------------------------
def _graph_colliders(graph):
    return {row['object_id']: row['hash'] for row in graph['anchors']['colliders']}


def check_collider_snapshot(graph, snapshot):
    """The geometry being simulated against must be what the recipe was written for."""
    expected = _graph_colliders(graph)
    actual = {k: _digest(v) for k, v in (snapshot or {}).items()}
    changed = sorted(k for k, v in expected.items() if actual.get(k) != v)
    _check(not changed, 'COLLIDER_DRIFT', f'colliders differ from the recipe: {changed[:5]}')
    return expected


def residue_document(vertices, faces, material=None) -> dict:
    """Resting geometry in the form ``state-delta/v1`` residues are applied from."""
    need(vertices and faces, 'A residue needs geometry')
    return {'schema': RESIDUE_SCHEMA, 'vertices': [[round(float(c), 6) for c in v] for v in vertices],
            'faces': [[int(i) for i in f] for f in faces], 'material': material}


def pin_frames(frames, out_dir, *, graph: VFXGraph, node_id: str, solver_kind: str, blender_version: str,
               substeps: int = 1, resolution=None, collider_snapshot=None, data_digests=None,
               domain_bounds_m=None, residue=None, residue_kind='debris') -> CacheManifest:
    """Copy baked files into ``out_dir`` and write the manifest that pins them.

    ``frames`` maps every graph frame of the node to a finished ``.vdb`` or
    ``.abc``. ``out_dir`` holds one node's cache and is written once: the files
    appear first and the manifest last, so a partial pin never verifies.
    """
    node = graph.node(node_id)
    span = [node['start_frame'], node['end_frame']]
    wanted = list(range(*span))
    missing = [i for i in wanted if i not in frames]
    _check(not missing, 'MISSING_FRAME', f'no baked file for frames {missing[:5]}')
    need(set(frames) == set(wanted), 'Baked frames fall outside the node window')
    need(len(wanted) <= MAX_FRAMES, 'Cache exceeds the frame budget')
    colliders = check_collider_snapshot(graph, collider_snapshot)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir = out_dir.resolve()
    final = out_dir / 'caches' / node_id
    need(not (out_dir / MANIFEST_NAME).exists() and not final.exists(),
         f'{out_dir} already holds a cache; bake into a fresh directory')
    (out_dir / 'caches').mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=out_dir / 'caches', prefix='.pin-'))
    residue_path = None
    try:
        entries, total = {}, 0
        for number in wanted:
            source = Path(frames[number])
            need(source.is_file() and not source.is_symlink(), f'Frame {number}: not a regular file')
            size = source.stat().st_size
            need(0 < size <= MAX_FRAME_BYTES, f'Frame {number} is empty or exceeds the per-frame byte budget')
            kind = _kind_of(source)
            need(kind is not None and source.suffix.lower() == '.' + kind, f'Frame {number} is not a .vdb or .abc')
            total += size
            need(total <= MAX_CACHE_BYTES, 'Cache exceeds the total byte budget')
            name = f'f_{number:04d}.{kind}'
            target = stage / name
            shutil.copyfile(source, target)
            with target.open('rb+') as handle:
                os.fsync(handle.fileno())
            entries[str(number)] = {'rel_path': f'caches/{node_id}/{name}', 'sha256': sha256_file(target),
                                    'data_sha256': _digest((data_digests or {}).get(number)),
                                    'bytes': size, 'format': kind}
        need(len({e['format'] for e in entries.values()}) == 1, 'A cache uses one format')

        residue_ref = None
        if residue is not None:
            need(residue.get('schema') == RESIDUE_SCHEMA, f'Residue is a {RESIDUE_SCHEMA} document')
            payload = canonical_json_bytes(residue)
            digest = hashlib.sha256(payload).hexdigest()
            relative = f'residues/{node_id}.{digest[:16]}.json'
            residue_path = out_dir / relative
            residue_path.parent.mkdir(exist_ok=True)
            residue_path.write_bytes(payload)
            residue_ref = {'id': f'res_{node_id}', 'kind': residue_kind, 'artifact_uri': relative,
                           'sha256': digest, 'format': 'json'}

        data = {'schema': CACHE_SCHEMA, 'graph_sha256': graph.sha256, 'node_id': node_id,
                'blender_version': blender_version, 'solver_kind': solver_kind,
                'resolution': list(resolution) if resolution is not None else None, 'substeps': substeps,
                'seed': node['seed_derived'], 'collider_hashes': colliders, 'frame_range': span,
                'fps_rational': [graph['clock']['fps_num'], graph['clock']['fps_den']], 'frames': entries}
        if residue_ref is not None:
            data['residue_ref'] = residue_ref
        if domain_bounds_m is not None:
            data['domain_bounds_m'] = [[float(v) for v in row] for row in domain_bounds_m]
        _validate(data)
        os.rename(stage, final)
        try:
            write_json_atomic(out_dir / MANIFEST_NAME, data)
        except BaseException:
            shutil.rmtree(final, ignore_errors=True)
            raise
    except BaseException:
        if residue_path is not None:
            residue_path.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return CacheManifest(data, out_dir)


def state_delta_record(manifest: CacheManifest, *, source_shot_id: str, end_frame: int, decals=(),
                       removed=(), transforms=()) -> dict:
    """The ``state-delta/v1`` that carries this cache's residue into the next shot.

    Apply it with ``artifact_root=manifest.base_dir``. ``decals`` and ``transforms``
    come from :func:`vfx_engine.builders.rest_anchors`; ``removed`` names the bound
    entities the effect destroyed. The next shot must bind every entity named in
    ``removed`` or ``transforms``.
    """
    from world_engine.kits_and_assembly import DELTA_SCHEMA, validate_state_delta

    residue = manifest.data.get('residue_ref')
    need(residue is not None and residue['format'] == 'json', 'This cache left no mesh residue')
    num, den = manifest['fps_rational']
    return validate_state_delta({'schema': DELTA_SCHEMA, 'source_shot_id': source_shot_id, 'end_frame': end_frame,
                                 'fps_rational': f'{num}/{den}',
                                 'sim_residues': [{k: residue[k] for k in ('id', 'kind', 'artifact_uri', 'sha256')}],
                                 'decals': list(decals), 'removed': list(removed), 'transforms': list(transforms)})


# ---- energy curve ----------------------------------------------------------------
@dataclass(frozen=True)
class ScalarTrack:
    """Per-frame brightness, position and size of an effect, for lights and audio gain."""

    samples: tuple
    radiance_source: str

    def __post_init__(self):
        frames = [s['frame'] for s in self.samples]
        need(frames and frames == sorted(set(frames)), 'A track has samples in increasing frame order')

    @property
    def peak(self) -> float:
        return max(s['peak_radiance'] for s in self.samples)

    def at(self, frame: int) -> dict:
        """The latest sample at or before ``frame``; dark outside the track."""
        first, last = self.samples[0], self.samples[-1]
        if frame < first['frame'] or frame > last['frame']:
            edge = first if frame < first['frame'] else last
            return {**edge, 'frame': frame, 'peak_radiance': 0.0}
        row = next(s for s in reversed(self.samples) if s['frame'] <= frame)
        return {**row, 'frame': frame}

    def gain(self, frame: int) -> float:
        """Brightness relative to the track's own peak, in ``[0, 1]``."""
        peak = self.peak
        return self.at(frame)['peak_radiance'] / peak if peak > 0 else 0.0

    def to_dict(self):
        return {'schema': TRACK_SCHEMA, 'radiance_source': self.radiance_source,
                'samples': [dict(s) for s in self.samples]}

    @classmethod
    def from_dict(cls, value):
        need(isinstance(value, dict) and value.get('schema') == TRACK_SCHEMA, f'Expected {TRACK_SCHEMA}')
        return cls(tuple(dict(s) for s in value['samples']), value['radiance_source'])


def grid_moments(values, origin=(0, 0, 0)):
    """``(peak, centroid, mean square radius)`` of a dense 3-D field, in index units.

    Uses the three marginal sums, so memory stays near the size of the field.
    Each voxel is measured at its centre. An empty field returns zeros and a
    ``None`` centroid.
    """
    field_ = np.clip(np.nan_to_num(np.asarray(values, np.float32), nan=0.0, posinf=0.0, neginf=0.0), 0, None)
    need(field_.ndim == 3, 'A scalar grid is three-dimensional')
    total = float(field_.sum(dtype=np.float64))
    if total <= 0:
        return 0.0, None, np.zeros(3)
    centroid, spread = np.zeros(3), np.zeros(3)
    for axis in range(3):
        marginal = field_.sum(axis=tuple(a for a in range(3) if a != axis), dtype=np.float64)
        coordinate = origin[axis] + np.arange(field_.shape[axis]) + 0.5
        centroid[axis] = float(marginal @ coordinate) / total
        spread[axis] = float(marginal @ (coordinate - centroid[axis]) ** 2) / total
    return float(field_.max()), centroid, spread


def point_moments(points, weights):
    """Weighted ``(centroid, mean square radius per axis)`` of points."""
    points = np.asarray(points, float).reshape(-1, 3)
    weights = np.asarray(weights, float).reshape(-1)
    total = weights.sum()
    if not len(points) or total <= 0:
        return None, np.zeros(3)
    centroid = (weights[:, None] * points).sum(0) / total
    return centroid, (weights[:, None] * (points - centroid) ** 2).sum(0) / total


def _sample(frame, peak, centroid, spread, fallback):
    # A uniformly filled ball of radius R has mean square radius 3R²/5.
    radius = math.sqrt(5 / 3 * float(np.sum(spread)))
    where = fallback if centroid is None else centroid
    return {'frame': frame, 'peak_radiance': float(peak), 'centroid_world_m': [float(v) for v in where],
            'eff_radius_m': radius}


def extract_energy_curve(cache_path, manifest: CacheManifest, *, decoder=None, bpy=None) -> ScalarTrack:
    """One pass over baked frames, without re-simulating.

    ``cache_path`` is the directory holding the cache. ``decoder(path, frame)``
    returns ``(peak, centroid_world_m or None, per_axis_mean_square_m2, source)``;
    by default ``.vdb`` is read with OpenVDB and ``.abc`` through ``bpy``.
    """
    base = Path(cache_path).resolve()
    if decoder is None:
        if manifest.format == 'vdb':
            decoder = _vdb_decoder(manifest)
        else:
            need(bpy is not None, 'Reading an Alembic cache needs Blender; pass bpy')
            decoder = _alembic_decoder(bpy)
    bounds = manifest.data.get('domain_bounds_m')
    fallback = [(a + b) / 2 for a, b in zip(*bounds)] if bounds else [0.0, 0.0, 0.0]
    samples, sources = [], set()
    for number in manifest.frame_numbers:
        entry = manifest.data['frames'][str(number)]
        path = _verify_file(base, entry['rel_path'], entry['bytes'], entry['sha256'], f'frame {number}')
        peak, centroid, spread, source = decoder(path, number)
        sample = _sample(number, peak, centroid, spread, fallback)
        fallback = sample['centroid_world_m']
        samples.append(sample)
        if source:
            sources.add(source)
    return ScalarTrack(tuple(samples), '+'.join(sorted(sources)) or 'empty')


# ---- decoding (Blender's bundled libraries) --------------------------------------
def _openvdb():
    for attempt in range(2):
        for name in ('openvdb', 'pyopenvdb'):
            try:
                return __import__(name)
            except ImportError:
                continue
        bpy = sys.modules.get('bpy')
        if attempt or bpy is None:
            break
        # The ``bpy`` wheel ships the bindings but leaves their folder off the path.
        bundled = (Path(bpy.utils.resource_path('LOCAL')) / 'python' / 'lib'
                   / f'python{sys.version_info[0]}.{sys.version_info[1]}' / 'site-packages')
        if not bundled.is_dir():
            break
        sys.path.append(str(bundled))
    raise RuntimeError('OpenVDB is not importable; run inside Blender, which bundles it')


def _read_grid(grid):
    """``(dense array, index origin)`` over the active voxels of one grid."""
    low, high = grid.evalActiveVoxelBoundingBox()
    shape = tuple(int(b) - int(a) + 1 for a, b in zip(low, high))
    if grid.activeVoxelCount() == 0 or min(shape) <= 0:
        return np.zeros((0, 0, 0), np.float32), (0, 0, 0)
    need(math.prod(shape) <= MAX_GRID_VOXELS, 'Volume grid exceeds the voxel budget')
    vector = 'vec3' in str(grid.valueTypeName).lower()
    array = np.zeros(shape + ((3,) if vector else ()), np.float32)
    grid.copyToArray(array, ijk=tuple(int(v) for v in low))
    return array, tuple(int(v) for v in low)


def _basis(grid):
    """World position of the index origin and the world step along each index axis."""
    origin = np.array(grid.transform.indexToWorld((0, 0, 0)), float)
    steps = [np.array(grid.transform.indexToWorld(tuple(int(i == a) for i in range(3))), float) - origin
             for a in range(3)]
    return origin, np.array(steps)


def vdb_digest(path) -> str:
    """SHA-256 of every grid's name, type, transform and voxel values."""
    vdb = _openvdb()
    grids, _ = vdb.readAll(str(path))
    digest = hashlib.sha256()
    for grid in sorted(grids, key=lambda g: g.name):
        array, origin = _read_grid(grid)
        start, steps = _basis(grid)
        digest.update(canonical([grid.name, str(grid.valueTypeName), list(origin), list(array.shape),
                                 np.round(start, 8).tolist(), np.round(steps, 8).tolist()]).encode())
        digest.update(np.ascontiguousarray(array, dtype='<f4').tobytes())
    return digest.hexdigest()


def _vdb_decoder(manifest):
    vdb = _openvdb()
    bounds, resolution = manifest.data.get('domain_bounds_m'), manifest.data.get('resolution')

    def decode(path, frame):
        grids, _ = vdb.readAll(str(path))
        named = {g.name: g for g in grids}
        choices = [n for n in EMISSION_GRIDS if n in named and named[n].activeVoxelCount()]
        name = choices[0] if choices else ('density' if 'density' in named else None)
        if name is None:
            return 0.0, None, np.zeros(3), None
        array, origin = _read_grid(named[name])
        if array.ndim != 3 or not array.size:
            return 0.0, None, np.zeros(3), None
        peak, centroid, spread = grid_moments(array, origin)
        if centroid is None:
            return 0.0, None, np.zeros(3), None
        source = 'emission' if name in EMISSION_GRIDS else 'density'
        if bounds and resolution:
            # A solver domain: voxel index space spans the domain box.
            low = np.array(bounds[0], float)
            step = (np.array(bounds[1], float) - low) / np.array(resolution, float)
            return peak, low + centroid * step, spread * step ** 2, source
        start, steps = _basis(named[name])
        return (peak, start + (centroid - 0.5) @ steps, spread * np.sum(steps ** 2, axis=1), source)

    return decode


def mesh_digest(vertices, faces) -> str:
    """SHA-256 of a mesh, with positions quantised to 10 µm."""
    digest = hashlib.sha256()
    points = np.rint(np.asarray(vertices, float).reshape(-1, 3) / POSITION_QUANTUM_M).astype('<i8')
    digest.update(canonical([len(points), [list(map(int, f)) for f in faces]]).encode())
    digest.update(np.ascontiguousarray(points).tobytes())
    return digest.hexdigest()


def surface_moments(vertices, triangles, previous=None, dt=None):
    """Area-weighted placement of a mesh and its mean squared speed (the ``kinetic`` radiance)."""
    points = np.asarray(vertices, float).reshape(-1, 3)
    tris = np.asarray(triangles, int).reshape(-1, 3)
    if not len(tris):
        return 0.0, None, np.zeros(3)
    a, b, c = points[tris[:, 0]], points[tris[:, 1]], points[tris[:, 2]]
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
    centroid, spread = point_moments((a + b + c) / 3, area)
    energy = 0.0
    if previous is not None and dt and np.shape(previous) == points.shape and area.sum() > 0:
        speed2 = np.sum(((points - np.asarray(previous, float)) / dt) ** 2, axis=1)
        energy = float((area * speed2[tris].mean(axis=1)).sum() / area.sum())
    return energy, centroid, spread


def world_mesh(bpy, obj):
    """``(world vertices, triangles)`` of an evaluated object."""
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        vertices = [list(evaluated.matrix_world @ v.co) for v in mesh.vertices]
        triangles = [list(t.vertices) for t in mesh.loop_triangles]
    finally:
        evaluated.to_mesh_clear()
    return vertices, triangles


def hash_colliders(bpy, names) -> dict:
    """``{name: sha256}`` of each collider's evaluated world geometry, for recipes and bakes."""
    out = {}
    for name in sorted(names):
        obj = bpy.data.objects.get(name)
        need(obj is not None, f'Collider {name!r} is not in the scene')
        out[name] = mesh_digest(*world_mesh(bpy, obj))
    return out


def _alembic_decoder(bpy):
    state = {'previous': None, 'frame': None}

    def decode(path, frame):
        before = set(bpy.data.objects)
        try:
            result = bpy.ops.wm.alembic_import(filepath=str(path), as_background_job=False,
                                               set_frame_range=False)
            need('FINISHED' in result, f'Blender could not read {path.name}')
            vertices, triangles = [], []
            for obj in sorted(set(bpy.data.objects) - before, key=lambda o: o.name):
                if obj.type == 'MESH':
                    v, t = world_mesh(bpy, obj)
                    triangles += [[i + len(vertices) for i in tri] for tri in t]
                    vertices += v
        finally:
            for obj in set(bpy.data.objects) - before:
                bpy.data.objects.remove(obj, do_unlink=True)
        render = bpy.context.scene.render
        adjacent = state['frame'] == frame - 1
        energy, centroid, spread = surface_moments(vertices, triangles, state['previous'] if adjacent else None,
                                                   render.fps_base / render.fps)
        state.update(previous=vertices, frame=frame)
        return energy, centroid, spread, 'kinetic'

    return decode


# ---- baking ----------------------------------------------------------------------
SIMULATED = {'volumetric': 'mantaflow', 'liquid': 'mantaflow', 'geonodes': 'geonodes_sim',
             'destruction': 'bullet_fracture'}


def _bake_node(graph, node_id):
    if node_id is None:
        rows = [n for n in graph.nodes if n['type'] in SIMULATED]
        need(len(rows) == 1, 'Name node_id: the graph does not have exactly one simulated node')
        return rows[0]
    node = graph.node(node_id)
    need(node['type'] in SIMULATED, f'{node_id}: a {node["type"]} layer has nothing to bake')
    return node


def _domain(obj):
    modifier = next((m for m in obj.modifiers if m.type == 'FLUID' and m.fluid_type == 'DOMAIN'), None)
    need(modifier is not None, f'{obj.name} has no fluid domain')
    return modifier.domain_settings


def _surface_data(bpy, obj, facesets):
    """Per-triangle face set, corner UVs and smoothing of an evaluated object."""
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        slots = [slot.material for slot in evaluated.material_slots]
        layer = mesh.uv_layers.active
        sets, uvs, smooth = [], [], []
        for tri in mesh.loop_triangles:
            material = slots[tri.material_index] if tri.material_index < len(slots) else None
            name = material.name if material else None
            need(name in facesets, f'{obj.name}: material {name!r} is not one the cache was set up for')
            sets.append(facesets.index(name))
            uvs.extend(tuple(layer.uv[i].vector) if layer else (0.0, 0.0) for i in tri.loops)
            smooth.append(mesh.polygons[tri.polygon_index].use_smooth)
    finally:
        evaluated.to_mesh_clear()
    return sets, uvs, smooth


def _export_frame(bpy, scene, objects, path, *, facesets=None):
    """Write the evaluated geometry of ``objects`` at the current frame as one static ``.abc``.

    ``facesets`` lists material names; each triangle is then written into the
    face set of its material, so playback can restore surfaces. Blender numbers
    face sets alphabetically, hence the zero-padded proxy names.
    """
    vertices, triangles, sets, uvs, smooth = [], [], [], [], []
    for obj in objects:
        if obj.hide_render:
            continue
        v, t = world_mesh(bpy, obj)
        triangles += [[i + len(vertices) for i in tri] for tri in t]
        vertices += v
        if facesets:
            for rows, more in zip((sets, uvs, smooth), _surface_data(bpy, obj, facesets)):
                rows.extend(more)
    if not triangles:                 # keep the file readable on frames with nothing to show
        vertices, triangles = [[0.0, 0.0, 0.0]] * 3, [[0, 1, 2]]
        sets, uvs, smooth = [0], [(0.0, 0.0)] * 3, [False]
    mesh = bpy.data.meshes.new('vfx_export')
    mesh.from_pydata(vertices, [], triangles)
    proxies = []
    if facesets:
        for index in range(len(facesets)):
            proxies.append(bpy.data.materials.new(f'vfx_fs_{index:03d}'))
            mesh.materials.append(proxies[-1])
        mesh.polygons.foreach_set('material_index', sets)
        mesh.polygons.foreach_set('use_smooth', smooth)
        layer = mesh.uv_layers.new(name='UVMap')
        layer.uv.foreach_set('vector', [c for uv in uvs for c in uv])
    mesh.update()
    proxy = bpy.data.objects.new('vfx_export', mesh)
    scene.collection.objects.link(proxy)
    # ``selected=True`` reads real selection state, not a context override.
    layer = bpy.context.view_layer
    selected = [o for o in layer.objects if o.select_get()]
    try:
        for other in selected:
            other.select_set(False)
        proxy.select_set(True)
        need(proxy.select_get(), 'The export proxy could not be selected; export from the active view layer')
        result = bpy.ops.wm.alembic_export(filepath=str(path), start=scene.frame_current, end=scene.frame_current,
                                           selected=True, flatten=True, face_sets=bool(facesets),
                                           as_background_job=False)
        need('FINISHED' in result and path.is_file(), 'Blender did not finish the Alembic export')
    finally:
        for other in selected:
            other.select_set(True)
        bpy.data.objects.remove(proxy, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        for material in proxies:
            bpy.data.materials.remove(material)
    return vertices, triangles


def bake_and_pin(bpy, graph: VFXGraph, out_dir, *, collider_snapshot: dict, source, node_id=None,
                 substeps: int | None = None, frame_offset: int = 0, residue_material=None) -> CacheManifest:
    """Simulate one node at a fixed ``1 / (fps * substeps)`` step and pin the result.

    ``source`` is what the builders set up: the fluid domain object for
    ``volumetric``/``liquid``, or the list of objects to record for ``geonodes``
    and ``destruction``. Graph frame ``n`` is scene frame ``n + frame_offset``.
    ``destruction`` also records where its fragments came to rest.
    """
    node = _bake_node(graph, node_id)
    solver = SIMULATED[node['type']]
    # Inside the ``bpy`` module Mantaflow aborts the whole process, so refuse before touching a domain.
    need(solver != 'mantaflow' or bpy.app.binary_path != '',
         'Mantaflow bakes need the Blender application; it cannot run inside the bpy Python module')
    check_collider_snapshot(graph, collider_snapshot)
    objects = list(source) if isinstance(source, (list, tuple)) else [source]
    need(objects and all(o is not None for o in objects), 'Nothing to bake')
    # Breaking thresholds are impulses per step, so a destruction bake keeps the step it was built for.
    built_for = objects[0].get('vfx_substeps') if solver == 'bullet_fracture' else None
    if substeps is None:
        substeps = int(built_for or 2)
    need(type(substeps) is int and 1 <= substeps <= 100, 'substeps is 1..100')
    need(built_for is None or substeps == built_for,
         f'{node["id"]}: its bonds were built for {built_for} substeps; bake with that or rebuild')
    facesets = None
    if solver == 'bullet_fracture' and objects[0].get('vfx_facesets'):
        facesets = json.loads(objects[0]['vfx_facesets'])
    first, stop = node['start_frame'] + frame_offset, node['end_frame'] + frame_offset
    scene = bpy.context.scene
    render = scene.render
    saved = (render.fps, render.fps_base, scene.frame_start, scene.frame_end, scene.frame_current,
             render.threads_mode, render.threads)
    rate = parse_fps(f'{graph["clock"]["fps_num"]}/{graph["clock"]["fps_den"]}')
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=out_dir, prefix='.bake-'))
    frames, digests, residue, resolution, bounds = {}, {}, None, None, None
    try:
        render.fps, render.fps_base = rate.num, rate.den
        render.threads_mode, render.threads = 'FIXED', 1        # solvers sum in thread order
        scene.frame_start, scene.frame_end = first, stop - 1
        world = scene.rigidbody_world
        if solver == 'bullet_fracture':
            need(world is not None, 'Destruction needs a rigid body world')
            world.substeps_per_frame = substeps
            world.point_cache.frame_start, world.point_cache.frame_end = first, stop - 1

        if solver == 'mantaflow':
            domain = objects[0]
            settings = _domain(domain)
            corners = [domain.matrix_world @ _vector(c) for c in domain.bound_box]
            bounds = [[min(c[i] for c in corners) for i in range(3)], [max(c[i] for c in corners) for i in range(3)]]
            settings.cache_directory = str(stage / 'manta')
            settings.cache_type = 'ALL'
            settings.cache_frame_start, settings.cache_frame_end = first, stop - 1
            settings.use_adaptive_timesteps = True
            settings.timesteps_min = settings.timesteps_max = substeps
            gas = settings.domain_type == 'GAS'
            if gas:
                settings.cache_data_format = 'OPENVDB'
                settings.use_adaptive_domain = False
            else:
                settings.use_mesh = True
            with bpy.context.temp_override(scene=scene, active_object=domain, object=domain,
                                           selected_objects=[domain]):
                result = bpy.ops.fluid.bake_all()
            need('FINISHED' in result, 'Mantaflow did not finish the bake')
            if gas:
                evaluated = domain.evaluated_get(bpy.context.evaluated_depsgraph_get())
                resolution = [int(v) for v in _domain(evaluated).domain_resolution]
                if not all(v > 0 for v in resolution):
                    resolution = [int(v) for v in settings.domain_resolution]
                baked = {int(m.group(1)): p for p in (stage / 'manta' / 'data').glob('*.vdb')
                         if (m := re.search(r'(\d+)$', p.stem))}
                for number in range(node['start_frame'], node['end_frame']):
                    path = baked.get(number + frame_offset)
                    _check(path is not None, 'MISSING_FRAME', f'Mantaflow wrote no grid for frame {number}')
                    frames[number], digests[number] = path, vdb_digest(path)

        if not frames:
            last = None
            for scene_frame in range(first, stop):
                scene.frame_set(scene_frame)          # in order: simulations depend on their past
                path = stage / f'e_{scene_frame - frame_offset:04d}.abc'
                vertices, triangles = _export_frame(bpy, scene, objects, path, facesets=facesets)
                frames[scene_frame - frame_offset] = path
                digests[scene_frame - frame_offset] = mesh_digest(vertices, triangles)
                last = vertices, triangles
            if solver == 'bullet_fracture':
                residue = residue_document(*last, material=residue_material)

        return pin_frames(frames, out_dir, graph=graph, node_id=node['id'], solver_kind=solver,
                          blender_version=bpy.app.version_string, substeps=substeps, resolution=resolution,
                          collider_snapshot=collider_snapshot, data_digests=digests, domain_bounds_m=bounds,
                          residue=residue)
    finally:
        render.fps, render.fps_base = saved[0], saved[1]
        scene.frame_start, scene.frame_end = saved[2], saved[3]
        scene.frame_set(saved[4])
        render.threads_mode, render.threads = saved[5], saved[6]
        shutil.rmtree(stage, ignore_errors=True)


def _vector(values):
    from mathutils import Vector

    return Vector(values)


# ---- caches of a placed effect -----------------------------------------------------
def load_scene_caches(root, paths: dict, graph: VFXGraph, *, blender_version=None) -> dict:
    """``{node_id: CacheManifest}`` for manifest paths relative to ``root``, each verified against ``graph``."""
    root, out = Path(root), {}
    for node_id, relative in sorted(paths.items()):
        path = _inside(root.resolve(), relative)
        report = verify_cache(path, expected_graph=graph, blender_version=blender_version)
        _check(report['node_id'] == node_id, 'INVALID_MANIFEST', f'{relative} is the cache of {report["node_id"]}')
        out[node_id] = CacheManifest.load(path)
    return out


def resolve_scene_effect(root, entry: dict, fps, *, blender_version=None):
    """``(graph, caches, record)`` for a placed effect. Every simulated layer must be pinned and intact."""
    graph = compile_scene_effect(entry, fps)
    missing = uncached_layers(graph, entry['caches'])
    if missing:
        raise CacheVerificationError('MISSING_FRAME', f'{graph["brief_id"]}: no pinned cache for {", ".join(missing)}; '
                                                      'bake it first')
    stray = sorted(set(entry['caches']) - {n['id'] for n in graph.nodes if n['type'] in SIMULATED_BUILDERS})
    if stray:
        raise CacheVerificationError('INVALID_MANIFEST', f'{graph["brief_id"]}: no simulated layer is called '
                                                         f'{", ".join(stray)}')
    caches = load_scene_caches(root, entry['caches'], graph, blender_version=blender_version)
    return graph, caches, effect_record(entry, graph, {k: c.sha256 for k, c in caches.items()})
